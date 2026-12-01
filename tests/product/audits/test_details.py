from dataclasses import replace
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from shenban.api.app import create_app
from shenban.api.service import SpeechService
from shenban.product.audits.models import AuditView
from shenban.product.identity import provision_identity
from shenban.product.identity.models import IdentityResponse, LoginRequest, Role
from shenban.product.identity.store import IdentityStore
from shenban.product.organizations.bootstrap import bootstrap_synthetic_organization
from shenban.product.organizations.mutations.models import MemberPermissions
from shenban.product.responses import ApiReply

from ..support import NoSpeech
from .support import AuditDetailCase


class MemberPermissionAuditDetailsTests(AuditDetailCase):
    def test_actual_role_scope_action_and_expiry_change_remains_available_after_suspension(self) -> None:
        member = self.accepted_member()
        self.now += timedelta(seconds=1)
        expiry = self.now + timedelta(minutes=30)
        changed = self.change_member(
            member,
            {
                "expectedRevision": 1,
                "role": "teacher",
                "resourceIds": [],
                "actions": [],
                "expiresAt": expiry.isoformat(),
            },
        )
        event = self.member_event(changed.data)
        reply = self.read_detail(event.audit_id)
        self.assertEqual(reply.data.event, event)
        difference = reply.data.permission_change
        self.assertIsNotNone(difference)
        assert difference is not None
        self.assertEqual(difference.operation_id, changed.meta.operation_id)
        self.assertEqual(difference.membership_id, member.membership_id)
        self.assertEqual(
            difference.before,
            MemberPermissions(
                role="admin",
                resource_ids=(UUID(self.org_id),),
                actions=("audit.read", "members.invite", "members.read", "members.update"),
                expires_at=member.expires_at,
                status="active",
                revision=1,
            ),
        )
        self.assertEqual(
            difference.after,
            MemberPermissions(
                role="teacher", resource_ids=(), actions=(), expires_at=expiry, status="active", revision=2
            ),
        )
        self.assertTrue(difference.policy_version)
        self.change_member(changed.data, {"expectedRevision": 2, "status": "suspended"})
        self.assertEqual(self.read_detail(event.audit_id).data, reply.data)
        self.assertGreaterEqual(reply.meta.server_time, event.server_time)

    def test_read_only_reader_can_see_minimal_history_but_not_the_actors_private_receipt(self) -> None:
        member = self.accepted_member()
        changed = self.change_member(member, {"expectedRevision": 1, "actions": ["audit.read", "members.read"]})
        event = self.member_event(changed.data)
        reply = self.read_detail(event.audit_id, client=self.receiver)
        difference = reply.data.permission_change
        self.assertIsNotNone(difference)
        assert difference is not None
        self.assertIsNone(difference.policy_version)
        self.assertEqual(difference.before.revision, 1)
        self.assertEqual(difference.after.revision, 2)
        self.assertEqual(difference.after.actions, ("audit.read", "members.read"))
        private = self.receiver.get(
            f"/api/v1/member-operations/{changed.meta.operation_id}", params={"orgId": self.org_id}
        )
        self.assertEqual(private.status_code, 404)
        response = self.receiver.get(
            f"/api/v1/audit-events/{event.audit_id}", headers={"X-Organization-ID": self.org_id}
        )
        self.assertEqual(response.status_code, 200)
        for index, sensitive in enumerate(
            (
                "displayName",
                "userId",
                "createdBy",
                "inviteeContact",
                "identityProofRef",
                "token",
                "credential",
                "recording",
                "resultJson",
                "受邀账号",
                "邀请管理员",
                self.invitation_token,
                self.proof_ref,
                self.administrator.credential,
                self.recipient.credential,
            )
        ):
            with self.subTest(index=index):
                self.assertTrue(sensitive not in response.text, "权限详情包含敏感字段或秘密")

    def test_current_actions_root_resource_and_role_are_all_required(self) -> None:
        member = self.accepted_member()
        current = self.change_member(member, {"expectedRevision": 1, "actions": ["audit.read", "members.read"]}).data
        event = self.member_event(current)
        self.read_detail(event.audit_id, client=self.receiver)
        for actions, resources in (
            (["members.read"], [self.org_id]),
            (["audit.read"], [self.org_id]),
            (["audit.read", "members.read"], []),
        ):
            with self.subTest(actions=actions, resources=resources):
                current = self.change_member(
                    current,
                    {"expectedRevision": current.revision, "actions": actions, "resourceIds": resources},
                ).data
                response = self.receiver.get(
                    f"/api/v1/audit-events/{event.audit_id}", headers={"X-Organization-ID": self.org_id}
                )
                self.assertIn(response.status_code, (403, 404))
                self.assertNotIn("permissionChange", response.text)
        self.change_member(current, {"expectedRevision": current.revision, "role": "teacher", "actions": []})
        response = self.receiver.get(
            f"/api/v1/audit-events/{event.audit_id}", headers={"X-Organization-ID": self.org_id}
        )
        self.assertIn(response.status_code, (403, 404))

    def test_expiry_denies_reader_but_preserves_admin_access_to_expired_targets_history(self) -> None:
        member = self.accepted_member()
        changed = self.change_member(member, {"expectedRevision": 1, "actions": ["audit.read", "members.read"]})
        event = self.member_event(changed.data)
        self.read_detail(event.audit_id, client=self.receiver)
        self.now = member.expires_at + timedelta(seconds=1)
        response = self.receiver.get(
            f"/api/v1/audit-events/{event.audit_id}", headers={"X-Organization-ID": self.org_id}
        )
        self.assertIn(response.status_code, (403, 404))
        self.read_detail(event.audit_id)

    def test_suspension_rejects_old_cookie_and_new_login_cannot_use_old_qualifications(self) -> None:
        member = self.accepted_member()
        changed = self.change_member(member, {"expectedRevision": 1, "status": "suspended"})
        event = self.member_event(changed.data)
        path = f"/api/v1/audit-events/{event.audit_id}"
        rejected = self.receiver.get(path, headers={"X-Organization-ID": self.org_id})
        self.assertEqual(rejected.status_code, 401)
        issued = IdentityStore(self.settings).issue(self.recipient.user_id, self.now)
        with self.client() as current:
            login = current.post(
                "/api/v1/session/login", json=LoginRequest(credential=issued.credential).model_dump(by_alias=True)
            )
            self.assertEqual(login.status_code, 200)
            rejected = current.get(path, headers={"X-Organization-ID": self.org_id})
            self.assertIn(rejected.status_code, (403, 404))
        difference = self.read_detail(event.audit_id).data.permission_change
        self.assertIsNotNone(difference)
        assert difference is not None
        self.assertEqual((difference.before.status, difference.after.status), ("active", "suspended"))

    def test_explicit_organization_does_not_expand_accounts_or_cross_event_scope(self) -> None:
        member = self.accepted_member()
        changed = self.change_member(member, {"expectedRevision": 1, "actions": ["members.read"]})
        event = self.member_event(changed.data)
        path = f"/api/v1/audit-events/{event.audit_id}"
        another = bootstrap_synthetic_organization(
            self.settings,
            "另一个审计机构",
            self.administrator.user_id,
            self.now + timedelta(days=1),
            uuid4(),
            clock=lambda: self.now,
        )
        selected = self.sender.get(path, headers={"X-Organization-ID": another.organization.org_id})
        self.assertEqual(selected.status_code, 404)
        self.assertEqual(self.sender.get(path).status_code, 422)
        duplicate = self.sender.get(
            path, headers=[("X-Organization-ID", self.org_id), ("X-Organization-ID", self.org_id)]
        )
        self.assertEqual(duplicate.status_code, 422)
        invalid = self.sender.get("/api/v1/audit-events/not-a-uuid", headers={"X-Organization-ID": self.org_id})
        self.assertEqual(invalid.status_code, 422)
        stranger = provision_identity(self.settings, "无机构管理员", (Role.ADMIN,), clock=lambda: self.now)
        with self.client() as unrelated:
            self.assertEqual(unrelated.get(path, headers={"X-Organization-ID": self.org_id}).status_code, 401)
            login = unrelated.post(
                "/api/v1/session/login", json=LoginRequest(credential=stranger.credential).model_dump(by_alias=True)
            )
            self.assertEqual(login.status_code, 200)
            self.assertEqual(unrelated.get(path, headers={"X-Organization-ID": self.org_id}).status_code, 404)

    def test_synthetic_closed_hides_history_from_existing_real_cookie(self) -> None:
        member = self.accepted_member()
        changed = self.change_member(member, {"expectedRevision": 1, "actions": ["members.read"]})
        event = self.member_event(changed.data)
        app = create_app(
            SpeechService(NoSpeech(), self.root / "audio"),
            product_settings=replace(self.settings, allow_synthetic_data=False),
            product_clock=lambda: self.now,
        )
        with TestClient(app, base_url="https://testserver") as closed:
            closed.cookies.update(self.sender.cookies)
            me = closed.get("/api/v1/me")
            self.assertEqual(me.status_code, 200)
            self.assertEqual(IdentityResponse.model_validate_json(me.content).data.memberships, ())
            response = closed.get(f"/api/v1/audit-events/{event.audit_id}", headers={"X-Organization-ID": self.org_id})
            self.assertEqual(response.status_code, 404)
            self.assertNotIn("permissionChange", response.text)

    def test_events_other_than_membership_updated_have_no_permission_difference(self) -> None:
        self.accepted_member()
        response = self.sender.get("/api/v1/audit-events", headers={"X-Organization-ID": self.org_id})
        self.assertEqual(response.status_code, 200)
        events = ApiReply[tuple[AuditView, ...]].model_validate_json(response.content).data
        self.assertGreaterEqual(len(events), 3)
        for event in events:
            with self.subTest(action=event.action):
                self.assertNotEqual(event.action, "membership.updated")
                value = self.read_detail(event.audit_id).data
                self.assertEqual(value.event, event)
                self.assertIsNone(value.permission_change)

    def test_response_metadata_is_generated_after_the_read_finishes(self) -> None:
        member = self.accepted_member()
        changed = self.change_member(member, {"expectedRevision": 1, "actions": ["members.read"]})
        event = self.member_event(changed.data)

        def advancing_clock() -> datetime:
            self.now += timedelta(milliseconds=1)
            return self.now

        app = create_app(
            SpeechService(NoSpeech(), self.root / "audio"),
            product_settings=self.settings,
            product_clock=advancing_clock,
        )
        with TestClient(app, base_url="https://testserver") as current:
            current.cookies.update(self.sender.cookies)
            reply = self.read_detail(event.audit_id, client=current)
            self.assertEqual(reply.meta.server_time, self.now)
            self.assertGreater(reply.meta.server_time, event.server_time)
