from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Literal, Required, TypedDict
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from fastapi.testclient import TestClient

from shenban.api.app import create_app
from shenban.api.service import SpeechService
from shenban.product.audits.models import AuditView
from shenban.product.database import connect
from shenban.product.errors import ApiModel, ErrorResponse
from shenban.product.identity import provision_identity
from shenban.product.identity.models import IdentityResponse, Role
from shenban.product.identity.store import IdentityStore
from shenban.product.organizations.bootstrap import bootstrap_synthetic_organization
from shenban.product.organizations.invitations.evidence import issue_synthetic_invitation_evidence
from shenban.product.organizations.invitations.models import CreatedMemberInvitation, InvitationAccepted
from shenban.product.organizations.members.models import MemberView
from shenban.product.responses import ApiReply

from ..support import NoSpeech
from .support import InvitationPayload, OrganizationInvitationTestCase


class MutationPayload(TypedDict, total=False):
    expectedRevision: Required[int]
    role: str
    resourceIds: list[str]
    actions: list[str]
    expiresAt: str
    status: str


class CompletedMemberOperation(ApiModel):
    operation_id: str
    org_id: str
    status: Literal["completed"]
    result: MemberView


class AcceptancePayload(TypedDict):
    token: str
    identityProofRef: str


class InvalidMutationPayload(TypedDict, total=False):
    expectedRevision: int | float | str | None
    expected_revision: int
    role: str | None
    resourceIds: list[str] | None
    resources: list[str]
    actions: list[str] | None
    expiresAt: str | None
    status: str | None
    userId: str
    orgId: str
    displayName: str
    createdBy: str


class MemberMutationTests(OrganizationInvitationTestCase):
    def pending_for(
        self, client: TestClient, csrf: str, user_id: str
    ) -> tuple[CreatedMemberInvitation, AcceptancePayload]:
        payload: InvitationPayload = {**self.body, "inviteeContact": f"local_research:{user_id}"}
        response = client.post(
            "/api/v1/ops/members",
            json=payload,
            headers={**self.headers, "X-CSRF-Token": csrf, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(response.status_code, 201)
        invitation = ApiReply[CreatedMemberInvitation].model_validate_json(response.content).data
        token = parse_qs(urlsplit(invitation.acceptance_path or "").fragment)["token"][0]
        proof = issue_synthetic_invitation_evidence(
            self.settings, user_id, invitation.invitation_id, clock=lambda: self.now
        )
        return invitation, {"token": token, "identityProofRef": proof.identity_proof_ref}

    def update(
        self, member: MemberView, body: MutationPayload, *, client: TestClient | None = None, csrf: str | None = None
    ) -> MemberView:
        response = (client or self.sender).patch(
            f"/api/v1/ops/members/{member.membership_id}",
            json=body,
            headers={**self.headers, "X-CSRF-Token": csrf or self.csrf, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(response.status_code, 200)
        return ApiReply[MemberView].model_validate_json(response.content).data

    def accepted_admin(self) -> MemberView:
        created = self.sender.post("/api/v1/ops/members", json=self.body, headers=self.headers)
        self.assertEqual(created.status_code, 201)
        invitation = ApiReply[CreatedMemberInvitation].model_validate_json(created.content).data
        self.assertIsNotNone(invitation.acceptance_path)
        token = parse_qs(urlsplit(invitation.acceptance_path or "").fragment)["token"][0]
        proof = issue_synthetic_invitation_evidence(
            self.settings, self.recipient.user_id, invitation.invitation_id, clock=lambda: self.now
        )
        accepted = self.receiver.post(
            f"/api/v1/invitations/{invitation.invitation_id}/accept",
            json={"token": token, "identityProofRef": proof.identity_proof_ref},
            headers={"X-CSRF-Token": self.receiver_csrf, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(accepted.status_code, 200)
        membership_id = ApiReply[InvitationAccepted].model_validate_json(accepted.content).data.membership_id
        listed = self.sender.get("/api/v1/ops/members", headers={"X-Organization-ID": self.org_id})
        self.assertEqual(listed.status_code, 200)
        return next(
            value
            for value in ApiReply[tuple[MemberView, ...]].model_validate_json(listed.content).data
            if value.membership_id == membership_id
        )

    def test_patch_returns_full_member_current_read_and_committed_snapshot_across_apps(self) -> None:
        member = self.accepted_admin()
        self.now += timedelta(seconds=1)
        path = f"/api/v1/ops/members/{member.membership_id}"
        key = str(uuid4())
        headers = {**self.headers, "Idempotency-Key": key}
        body: MutationPayload = {"expectedRevision": 1, "actions": ["members.read"]}
        changed = self.sender.patch(path, json=body, headers=headers)
        self.assertEqual(changed.status_code, 200)
        reply = ApiReply[MemberView].model_validate_json(changed.content)
        self.assertEqual(reply.data.display_name, "受邀账号")
        self.assertEqual(reply.data.created_at, member.created_at)
        self.assertEqual(reply.data.created_by, member.created_by)
        self.assertEqual(reply.data.updated_at, self.now)
        self.assertEqual(reply.data.actions, ("members.read",))
        self.assertEqual((reply.data.revision, reply.meta.revision), (2, 2))
        self.assertIsNotNone(reply.meta.operation_id)
        current = self.sender.get(path, headers={"X-Organization-ID": self.org_id})
        self.assertEqual(current.status_code, 200)
        self.assertEqual(ApiReply[MemberView].model_validate_json(current.content).data, reply.data)
        with self.client() as restored:
            restored.cookies.update(self.sender.cookies)
            replay = restored.patch(path, json=body, headers=headers)
            self.assertEqual(replay.status_code, 200)
            replayed = ApiReply[MemberView].model_validate_json(replay.content)
            self.assertEqual(replayed.data, reply.data)
            self.assertEqual(replayed.meta.operation_id, reply.meta.operation_id)
            operation = restored.get(
                f"/api/v1/member-operations/{reply.meta.operation_id}", params={"orgId": self.org_id}
            )
            self.assertEqual(operation.status_code, 200)
            snapshot = ApiReply[CompletedMemberOperation].model_validate_json(operation.content)
            self.assertEqual(snapshot.data.result, reply.data)
            self.assertEqual(snapshot.data.status, "completed")
            mismatch = restored.patch(path, json={**body, "actions": []}, headers=headers)
            self.assertEqual(mismatch.status_code, 409)
            self.assertEqual(ErrorResponse.model_validate_json(mismatch.content).error.code, "IDEMPOTENCY_MISMATCH")
        conflict = self.sender.patch(path, json=body, headers={**headers, "Idempotency-Key": str(uuid4())})
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(ErrorResponse.model_validate_json(conflict.content).error.current_revision, 2)

    def test_response_time_is_not_earlier_than_the_committed_member_update(self) -> None:
        member = self.accepted_admin()

        def advancing_clock() -> datetime:
            self.now += timedelta(milliseconds=1)
            return self.now

        app = create_app(
            SpeechService(NoSpeech(), self.root / "audio"),
            product_settings=self.settings,
            product_clock=advancing_clock,
        )
        with TestClient(app, base_url="https://testserver") as client:
            client.cookies.update(self.sender.cookies)
            response = client.patch(
                f"/api/v1/ops/members/{member.membership_id}",
                json={"expectedRevision": 1, "actions": ["members.read"]},
                headers=self.headers,
            )
            self.assertEqual(response.status_code, 200)
            reply = ApiReply[MemberView].model_validate_json(response.content)
            self.assertGreaterEqual(reply.meta.server_time, reply.data.updated_at)

    def test_suspension_revokes_cookies_credentials_and_pending_invitations_without_changing_other_org(self) -> None:
        member = self.accepted_admin()
        another = bootstrap_synthetic_organization(
            self.settings,
            "隔离机构",
            self.recipient.user_id,
            self.now + timedelta(days=1),
            uuid4(),
            clock=lambda: self.now,
        )
        invitee = provision_identity(self.settings, "后续受邀账号", (Role.GUARDIAN,), clock=lambda: self.now)
        invitation, acceptance = self.pending_for(self.receiver, self.receiver_csrf, invitee.user_id)
        unused = IdentityStore(self.settings).issue(self.recipient.user_id, self.now)
        suspended = self.update(member, {"expectedRevision": 1, "status": "suspended"})
        self.assertEqual((suspended.status, suspended.revision), ("suspended", 2))
        self.assertEqual(self.receiver.get("/api/v1/me").status_code, 401)
        with self.client() as fresh:
            self.assertEqual(
                fresh.post("/api/v1/session/login", json={"credential": unused.credential}).status_code, 401
            )
            issued = IdentityStore(self.settings).issue(self.recipient.user_id, self.now)
            login = fresh.post("/api/v1/session/login", json={"credential": issued.credential})
            self.assertEqual(login.status_code, 200)
            identity = IdentityResponse.model_validate_json(login.content).data
            states = {value.org_id: value.status for value in identity.memberships}
            self.assertEqual(states[self.org_id], "suspended")
            self.assertEqual(states[another.organization.org_id], "active")
            other = fresh.get("/api/v1/ops/members", headers={"X-Organization-ID": another.organization.org_id})
            self.assertEqual(other.status_code, 200)
            lost = fresh.get("/api/v1/ops/members", headers={"X-Organization-ID": self.org_id})
            self.assertEqual(lost.status_code, 404)
            restored = self.update(suspended, {"expectedRevision": 2, "status": "active"})
            self.assertEqual((restored.status, restored.revision), ("active", 3))
        current_invite = self.sender.get(
            f"/api/v1/ops/member-invitations/{invitation.invitation_id}", headers={"X-Organization-ID": self.org_id}
        )
        self.assertEqual(current_invite.status_code, 200)
        revoked = ApiReply[CreatedMemberInvitation].model_validate_json(current_invite.content).data
        self.assertEqual((revoked.status, revoked.revision), ("revoked", 2))
        with self.client() as invitee_client:
            login = invitee_client.post("/api/v1/session/login", json={"credential": invitee.credential})
            self.assertEqual(login.status_code, 200)
            csrf = IdentityResponse.model_validate_json(login.content).meta.csrf_token
            response = invitee_client.post(
                f"/api/v1/invitations/{invitation.invitation_id}/accept",
                json=acceptance,
                headers={"X-CSRF-Token": csrf, "Idempotency-Key": str(uuid4())},
            )
            self.assertEqual(response.status_code, 410)
            me = IdentityResponse.model_validate_json(invitee_client.get("/api/v1/me").content)
            self.assertEqual(me.data.memberships, ())
        self.assertEqual(self.receiver.get("/api/v1/me").status_code, 401)

    def test_operation_and_retry_require_current_original_scope_after_actor_loses_member_read(self) -> None:
        member = self.accepted_admin()
        path = f"/api/v1/ops/members/{member.membership_id}"
        key = str(uuid4())
        headers = {**self.headers, "X-CSRF-Token": self.receiver_csrf, "Idempotency-Key": key}
        body: MutationPayload = {"expectedRevision": 1, "actions": []}
        reduced = self.receiver.patch(path, json=body, headers=headers)
        self.assertEqual(reduced.status_code, 200)
        receipt = ApiReply[MemberView].model_validate_json(reduced.content)
        operation_path = f"/api/v1/member-operations/{receipt.meta.operation_id}"
        self.assertEqual(self.receiver.get(path, headers={"X-Organization-ID": self.org_id}).status_code, 404)
        self.assertEqual(self.receiver.patch(path, json=body, headers=headers).status_code, 404)
        self.assertEqual(self.receiver.get(operation_path, params={"orgId": self.org_id}).status_code, 404)
        suspended = self.update(receipt.data, {"expectedRevision": 2, "status": "suspended"})
        self.assertEqual(self.receiver.get(operation_path, params={"orgId": self.org_id}).status_code, 401)
        with self.client() as fresh:
            issued = IdentityStore(self.settings).issue(self.recipient.user_id, self.now)
            login = fresh.post("/api/v1/session/login", json={"credential": issued.credential})
            self.assertEqual(login.status_code, 200)
            csrf = IdentityResponse.model_validate_json(login.content).meta.csrf_token
            original = fresh.get(operation_path, params={"orgId": self.org_id})
            self.assertEqual(original.status_code, 403)
            cached = fresh.patch(path, json=body, headers={**headers, "X-CSRF-Token": csrf})
            self.assertEqual(cached.status_code, 403)
            me = IdentityResponse.model_validate_json(fresh.get("/api/v1/me").content)
            own_member = next(value for value in me.data.memberships if value.org_id == self.org_id)
            self.assertEqual((own_member.status, own_member.revision), ("suspended", 3))
            another_key = fresh.patch(
                path,
                json={"expectedRevision": 3, "status": "active"},
                headers={**headers, "X-CSRF-Token": csrf, "Idempotency-Key": str(uuid4())},
            )
            self.assertEqual(another_key.status_code, 403)
        current = self.sender.get(path, headers={"X-Organization-ID": self.org_id})
        self.assertEqual(ApiReply[MemberView].model_validate_json(current.content).data, suspended)
        self.assertEqual(self.sender.get(operation_path, params={"orgId": self.org_id}).status_code, 404)
        self.assertEqual(self.sender.get(operation_path, params={"orgId": str(uuid4())}).status_code, 404)

    def test_concurrent_retries_commit_one_revision_and_one_minimal_audit(self) -> None:
        member = self.accepted_admin()
        path = f"/api/v1/ops/members/{member.membership_id}"
        headers = {**self.headers, "Idempotency-Key": str(uuid4())}
        body: MutationPayload = {"expectedRevision": 1, "actions": ["members.read"]}

        def submit(_: int) -> tuple[int, ApiReply[MemberView]]:
            response = self.sender.patch(path, json=body, headers=headers)
            return response.status_code, ApiReply[MemberView].model_validate_json(response.content)

        with ThreadPoolExecutor(max_workers=4) as executor:
            replies = list(executor.map(submit, range(4)))
        self.assertEqual([status for status, _ in replies], [200, 200, 200, 200])
        self.assertEqual({reply.data.revision for _, reply in replies}, {2})
        self.assertEqual(len({reply.meta.operation_id for _, reply in replies}), 1)
        audits = self.sender.get(
            "/api/v1/audit-events",
            params={"resourceId": member.membership_id},
            headers={"X-Organization-ID": self.org_id},
        )
        self.assertEqual(audits.status_code, 200)
        events = ApiReply[tuple[AuditView, ...]].model_validate_json(audits.content).data
        updates = tuple(event for event in events if event.action == "membership.updated")
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0].diff.fields, ("actions",))
        self.assertEqual(updates[0].diff.revision, 2)
        self.assertNotIn("受邀账号", audits.text)
        self.assertNotIn("identityProofRef", audits.text)

    def test_account_identity_replacement_is_a_controlled_fault_and_cannot_reuse_activation(self) -> None:
        member = self.accepted_admin()
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE identity_users SET identity_subject = ? WHERE user_id = ?",
                (str(uuid4()), self.recipient.user_id),
            )
        response = self.sender.patch(
            f"/api/v1/ops/members/{member.membership_id}",
            json={"expectedRevision": 1, "status": "suspended"},
            headers={**self.headers, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(ErrorResponse.model_validate_json(response.content).error.code, "STATE_TRANSITION_INVALID")

    def test_last_administrator_is_protected_after_other_member_loses_management_actions_or_resources(self) -> None:
        member = self.accepted_admin()
        weakened = self.update(member, {"expectedRevision": 1, "actions": ["members.read"]})
        primary_path = f"/api/v1/ops/members/{self.seeded.membership.membership_id}"
        for body in (
            MutationPayload(expectedRevision=1, status="suspended"),
            MutationPayload(expectedRevision=1, actions=["members.read"]),
            MutationPayload(expectedRevision=1, resourceIds=[]),
        ):
            with self.subTest(body=body):
                response = self.sender.patch(
                    primary_path, json=body, headers={**self.headers, "Idempotency-Key": str(uuid4())}
                )
                self.assertEqual(response.status_code, 409)
                self.assertEqual(
                    ErrorResponse.model_validate_json(response.content).error.code, "STATE_TRANSITION_INVALID"
                )
        primary = self.sender.get(primary_path, headers={"X-Organization-ID": self.org_id})
        self.assertEqual(ApiReply[MemberView].model_validate_json(primary.content).data.revision, 1)
        self.assertEqual(self.sender.get("/api/v1/me").status_code, 200)
        restored = self.update(weakened, {"expectedRevision": 2, "actions": self.body["actions"]})
        self.assertEqual(restored.revision, 3)
        self.update(restored, {"expectedRevision": 3, "resourceIds": []})
        blocked = self.sender.patch(
            primary_path,
            json={"expectedRevision": 1, "status": "suspended"},
            headers={**self.headers, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(blocked.status_code, 409)

    def test_approved_role_change_uses_shared_policy_and_zero_default_actions_for_other_roles(self) -> None:
        member = self.accepted_admin()
        path = f"/api/v1/ops/members/{member.membership_id}"
        illegal = self.sender.patch(
            path,
            json={"expectedRevision": 1, "role": "teacher", "actions": ["members.read"]},
            headers={**self.headers, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(illegal.status_code, 403)
        teacher = self.update(member, {"expectedRevision": 1, "role": "teacher", "actions": []})
        self.assertEqual((teacher.role, teacher.actions, teacher.revision), (Role.TEACHER, (), 2))
        illegal_resource = self.sender.patch(
            path,
            json={"expectedRevision": 2, "resourceIds": [str(uuid4())]},
            headers={**self.headers, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(illegal_resource.status_code, 403)
        illegal_audio = self.sender.patch(
            path,
            json={"expectedRevision": 2, "role": "admin", "actions": ["audio.read"]},
            headers={**self.headers, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(illegal_audio.status_code, 403)
        restored = self.update(teacher, {"expectedRevision": 2, "role": "admin", "actions": self.body["actions"]})
        self.assertEqual((restored.role, restored.revision), (Role.ADMIN, 3))

    def test_self_expansion_and_mixed_suspension_cannot_use_the_reduction_path(self) -> None:
        self.accepted_admin()
        path = f"/api/v1/ops/members/{self.seeded.membership.membership_id}"
        cases: tuple[MutationPayload, ...] = (
            {"expectedRevision": 1, "expiresAt": (self.now + timedelta(days=2)).isoformat()},
            {"expectedRevision": 1, "resourceIds": [self.org_id, str(uuid4())]},
            {"expectedRevision": 1, "actions": [*self.body["actions"], "audio.read"]},
            {"expectedRevision": 1, "role": "algorithm", "actions": []},
            {
                "expectedRevision": 1,
                "status": "suspended",
                "actions": [],
                "expiresAt": (self.now + timedelta(days=2)).isoformat(),
            },
        )
        for body in cases:
            with self.subTest(body=body):
                result = self.sender.patch(path, json=body, headers={**self.headers, "Idempotency-Key": str(uuid4())})
                self.assertEqual(result.status_code, 403)
        current = self.sender.get(path, headers={"X-Organization-ID": self.org_id})
        self.assertEqual(ApiReply[MemberView].model_validate_json(current.content).data.revision, 1)
        self.assertEqual(self.sender.get("/api/v1/me").status_code, 200)

    def test_request_whitelist_strict_revision_and_required_unambiguous_headers(self) -> None:
        member = self.accepted_admin()
        path = f"/api/v1/ops/members/{member.membership_id}"
        cases: tuple[InvalidMutationPayload, ...] = (
            {"expectedRevision": True, "actions": []},
            {"expectedRevision": 1.0, "actions": []},
            {"expectedRevision": "1", "actions": []},
            {"expectedRevision": 0, "actions": []},
            {"expectedRevision": -1, "actions": []},
            {"actions": []},
            {"expected_revision": 1, "actions": []},
            {"expectedRevision": 1},
            {"expectedRevision": 1, "actions": None},
            {"expectedRevision": 1, "resourceIds": ["invalid"]},
            {"expectedRevision": 1, "expiresAt": "2026-12-02T08:00:00"},
            {"expectedRevision": 1, "status": "invited"},
            {"expectedRevision": 1, "status": "expired"},
            {"expectedRevision": 1, "role": "child"},
            {"expectedRevision": 1, "actions": ["members.*"]},
            {"expectedRevision": 1, "actions": [], "userId": self.administrator.user_id},
            {"expectedRevision": 1, "actions": [], "orgId": str(uuid4())},
            {"expectedRevision": 1, "actions": [], "createdBy": self.administrator.user_id},
            {"expectedRevision": 1, "actions": [], "displayName": "不得覆盖账号资料"},
            {"expectedRevision": 1, "resources": []},
        )
        for body in cases:
            with self.subTest(body=body):
                response = self.sender.patch(path, json=body, headers={**self.headers, "Idempotency-Key": str(uuid4())})
                self.assertEqual(response.status_code, 422)
                self.assertEqual(ErrorResponse.model_validate_json(response.content).error.code, "VALIDATION_FAILED")
        valid: MutationPayload = {"expectedRevision": 1, "actions": []}
        missing_key = self.sender.patch(
            path, json=valid, headers={"X-Organization-ID": self.org_id, "X-CSRF-Token": self.csrf}
        )
        self.assertEqual(missing_key.status_code, 422)
        self.assertEqual(self.sender.patch(path, json=valid, headers={"X-CSRF-Token": self.csrf}).status_code, 422)
        duplicated = self.sender.patch(
            path,
            json=valid,
            headers=[*self.headers.items(), ("X-Organization-ID", self.org_id)],
        )
        self.assertEqual(duplicated.status_code, 422)
        bad_match = self.sender.patch(path, json=valid, headers={**self.headers, "If-Match": '"2"'})
        self.assertEqual(bad_match.status_code, 422)
        no_csrf = self.sender.patch(
            path, json=valid, headers={"X-Organization-ID": self.org_id, "Idempotency-Key": str(uuid4())}
        )
        self.assertEqual(no_csrf.status_code, 403)
        cross_site = self.sender.patch(path, json=valid, headers={**self.headers, "Origin": "https://foreign.invalid"})
        self.assertEqual(cross_site.status_code, 403)

    def test_expired_member_cannot_be_restored_or_extended_around_acceptance(self) -> None:
        member = self.accepted_admin()
        self.now += timedelta(hours=1)
        path = f"/api/v1/ops/members/{member.membership_id}"
        for body in (
            MutationPayload(expectedRevision=1, status="active"),
            MutationPayload(expectedRevision=1, status="suspended"),
            MutationPayload(expectedRevision=1, expiresAt=(self.now + timedelta(days=1)).isoformat()),
        ):
            with self.subTest(body=body):
                response = self.sender.patch(path, json=body, headers={**self.headers, "Idempotency-Key": str(uuid4())})
                self.assertEqual(response.status_code, 409)
        current = self.sender.get(path, headers={"X-Organization-ID": self.org_id})
        view = ApiReply[MemberView].model_validate_json(current.content).data
        self.assertEqual((view.status, view.revision), ("expired", 1))
        self.assertEqual(
            self.sender.patch(
                f"/api/v1/ops/members/{self.seeded.membership.membership_id}",
                json={"expectedRevision": 1, "status": "suspended"},
                headers={**self.headers, "Idempotency-Key": str(uuid4())},
            ).status_code,
            409,
        )

    def test_controlled_legacy_invited_or_unverified_suspended_member_cannot_be_activated(self) -> None:
        member = self.accepted_admin()
        path = f"/api/v1/ops/members/{member.membership_id}"
        for stored_status in ("invited", "suspended"):
            with self.subTest(stored_status=stored_status):
                with connect(self.settings) as connection:
                    connection.execute(
                        "UPDATE product_memberships SET status = ?, activated_at = NULL, activation_kind = NULL, "
                        "activation_ref = NULL WHERE membership_id = ?",
                        (stored_status, member.membership_id),
                    )
                response = self.sender.patch(
                    path,
                    json={"expectedRevision": 1, "status": "active"},
                    headers={**self.headers, "Idempotency-Key": str(uuid4())},
                )
                self.assertEqual(response.status_code, 409)
                current = self.sender.get(path, headers={"X-Organization-ID": self.org_id})
                self.assertEqual(ApiReply[MemberView].model_validate_json(current.content).data.status, stored_status)

    def test_controlled_inactive_account_is_not_counted_as_the_remaining_administrator(self) -> None:
        self.accepted_admin()
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE identity_users SET status = 'suspended' WHERE user_id = ?", (self.recipient.user_id,)
            )
        self.assertEqual(self.receiver.get("/api/v1/me").status_code, 401)
        response = self.sender.patch(
            f"/api/v1/ops/members/{self.seeded.membership.membership_id}",
            json={"expectedRevision": 1, "status": "suspended"},
            headers={**self.headers, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.sender.get("/api/v1/me").status_code, 200)

    def test_controlled_invalid_activation_cannot_count_as_the_remaining_administrator(self) -> None:
        member = self.accepted_admin()
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE product_memberships SET activation_ref = ? WHERE membership_id = ?",
                (str(uuid4()), member.membership_id),
            )
        response = self.sender.patch(
            f"/api/v1/ops/members/{self.seeded.membership.membership_id}",
            json={"expectedRevision": 1, "status": "suspended"},
            headers={**self.headers, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.sender.get("/api/v1/me").status_code, 200)

    def test_different_concurrent_keys_cannot_overwrite_the_same_revision(self) -> None:
        member = self.accepted_admin()
        path = f"/api/v1/ops/members/{member.membership_id}"

        def submit(_: int) -> int:
            response = self.sender.patch(
                path,
                json={"expectedRevision": 1, "actions": []},
                headers={**self.headers, "Idempotency-Key": str(uuid4())},
            )
            if response.status_code == 409:
                self.assertEqual(ErrorResponse.model_validate_json(response.content).error.current_revision, 2)
            return int(response.status_code)

        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(submit, range(4)))
        self.assertEqual(sorted(results), [200, 409, 409, 409])
        current = self.sender.get(path, headers={"X-Organization-ID": self.org_id})
        self.assertEqual(ApiReply[MemberView].model_validate_json(current.content).data.revision, 2)
        audits = self.sender.get(
            "/api/v1/audit-events",
            params={"resourceId": member.membership_id},
            headers={"X-Organization-ID": self.org_id},
        )
        events = ApiReply[tuple[AuditView, ...]].model_validate_json(audits.content).data
        self.assertEqual(sum(event.action == "membership.updated" for event in events), 1)

    def test_controlled_commit_failure_rolls_back_member_session_invitation_and_retry_receipt(self) -> None:
        member = self.accepted_admin()
        invitee = provision_identity(self.settings, "回滚受邀账号", (Role.GUARDIAN,), clock=lambda: self.now)
        invitation, _ = self.pending_for(self.receiver, self.receiver_csrf, invitee.user_id)
        with connect(self.settings) as connection:
            connection.executescript(
                "CREATE TRIGGER controlled_member_history_failure BEFORE INSERT ON product_member_permission_history "
                "BEGIN SELECT RAISE(ABORT, 'controlled commit failure'); END;"
            )
        path = f"/api/v1/ops/members/{member.membership_id}"
        headers = {**self.headers, "Idempotency-Key": str(uuid4())}
        body: MutationPayload = {"expectedRevision": 1, "status": "suspended"}
        failed = self.sender.patch(path, json=body, headers=headers)
        self.assertEqual(failed.status_code, 409)
        current = self.sender.get(path, headers={"X-Organization-ID": self.org_id})
        view = ApiReply[MemberView].model_validate_json(current.content).data
        self.assertEqual((view.status, view.revision), ("active", 1))
        self.assertEqual(self.receiver.get("/api/v1/me").status_code, 200)
        pending = self.sender.get(
            f"/api/v1/ops/member-invitations/{invitation.invitation_id}", headers={"X-Organization-ID": self.org_id}
        )
        stored = ApiReply[CreatedMemberInvitation].model_validate_json(pending.content).data
        self.assertEqual((stored.status, stored.revision), ("invited", 1))
        audits = self.sender.get(
            "/api/v1/audit-events",
            params={"resourceId": member.membership_id},
            headers={"X-Organization-ID": self.org_id},
        )
        events = ApiReply[tuple[AuditView, ...]].model_validate_json(audits.content).data
        self.assertFalse(any(event.action == "membership.updated" for event in events))
        with connect(self.settings) as connection:
            connection.execute("DROP TRIGGER controlled_member_history_failure")
        retry = self.sender.patch(path, json=body, headers=headers)
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(ApiReply[MemberView].model_validate_json(retry.content).data.revision, 2)
        self.assertEqual(self.receiver.get("/api/v1/me").status_code, 401)

    def test_controlled_missing_invitation_store_rejects_mutation_without_false_success(self) -> None:
        with connect(self.settings) as connection:
            connection.execute("DROP TABLE product_member_invitations")
        path = f"/api/v1/ops/members/{self.seeded.membership.membership_id}"
        response = self.sender.patch(
            path,
            json={"expectedRevision": 1, "expiresAt": (self.now + timedelta(hours=12)).isoformat()},
            headers={**self.headers, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(response.status_code, 503)
        current = self.sender.get(path, headers={"X-Organization-ID": self.org_id})
        self.assertEqual(ApiReply[MemberView].model_validate_json(current.content).data.revision, 1)

    def test_cross_organization_and_global_admin_role_cannot_select_an_unowned_member(self) -> None:
        member = self.accepted_admin()
        other = bootstrap_synthetic_organization(
            self.settings,
            "其他机构隔离",
            self.administrator.user_id,
            self.now + timedelta(days=1),
            uuid4(),
            clock=lambda: self.now,
        )
        path = f"/api/v1/ops/members/{member.membership_id}"
        headers = {**self.headers, "X-Organization-ID": other.organization.org_id, "Idempotency-Key": str(uuid4())}
        self.assertEqual(self.sender.get(path, headers=headers).status_code, 404)
        self.assertEqual(
            self.sender.patch(path, json={"expectedRevision": 1, "actions": []}, headers=headers).status_code, 404
        )
        outsider = provision_identity(self.settings, "无机构管理员", (Role.ADMIN,), clock=lambda: self.now)
        with self.client() as outsider_client:
            signed = outsider_client.post("/api/v1/session/login", json={"credential": outsider.credential})
            self.assertEqual(signed.status_code, 200)
            csrf = IdentityResponse.model_validate_json(signed.content).meta.csrf_token
            result = outsider_client.patch(
                path,
                json={"expectedRevision": 1, "status": "suspended"},
                headers={**self.headers, "X-CSRF-Token": csrf, "Idempotency-Key": str(uuid4())},
            )
            self.assertEqual(result.status_code, 404)

    def test_self_suspension_with_a_real_second_admin_revokes_the_calling_session(self) -> None:
        self.accepted_admin()
        path = f"/api/v1/ops/members/{self.seeded.membership.membership_id}"
        response = self.sender.patch(
            path,
            json={"expectedRevision": 1, "status": "suspended"},
            headers={**self.headers, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(response.status_code, 200)
        reply = ApiReply[MemberView].model_validate_json(response.content)
        self.assertEqual(reply.data.status, "suspended")
        self.assertEqual(self.sender.get("/api/v1/me").status_code, 401)
        current = self.receiver.get(path, headers={"X-Organization-ID": self.org_id})
        self.assertEqual(ApiReply[MemberView].model_validate_json(current.content).data.status, "suspended")
        with self.client() as restored:
            issued = IdentityStore(self.settings).issue(self.administrator.user_id, self.now)
            self.assertEqual(
                restored.post("/api/v1/session/login", json={"credential": issued.credential}).status_code, 200
            )
            operation = restored.get(
                f"/api/v1/member-operations/{reply.meta.operation_id}", params={"orgId": self.org_id}
            )
            self.assertEqual(operation.status_code, 404)
            me = IdentityResponse.model_validate_json(restored.get("/api/v1/me").content)
            own_member = next(value for value in me.data.memberships if value.org_id == self.org_id)
            self.assertEqual((own_member.status, own_member.revision), ("suspended", 2))

    def test_permission_reduction_revokes_even_expired_pending_invites_and_grants_do_not_restore_them(self) -> None:
        member = self.accepted_admin()
        invitee = provision_identity(self.settings, "已过期受邀账号", (Role.GUARDIAN,), clock=lambda: self.now)
        invitation, _ = self.pending_for(self.receiver, self.receiver_csrf, invitee.user_id)
        self.now += timedelta(minutes=31)
        invitation_path = f"/api/v1/ops/member-invitations/{invitation.invitation_id}"
        before = self.sender.get(invitation_path, headers={"X-Organization-ID": self.org_id})
        self.assertEqual(ApiReply[CreatedMemberInvitation].model_validate_json(before.content).data.status, "expired")
        reduced = self.update(member, {"expectedRevision": 1, "actions": ["members.read"]})
        self.update(reduced, {"expectedRevision": 2, "actions": self.body["actions"]})
        after = self.sender.get(invitation_path, headers={"X-Organization-ID": self.org_id})
        value = ApiReply[CreatedMemberInvitation].model_validate_json(after.content).data
        self.assertEqual((value.status, value.revision), ("revoked", 2))

    def test_original_actor_cannot_recover_another_members_private_snapshot_after_losing_original_read_scope(
        self,
    ) -> None:
        actor = self.accepted_admin()
        bootstrap_synthetic_organization(
            self.settings,
            "操作者其他机构",
            self.recipient.user_id,
            self.now + timedelta(days=1),
            uuid4(),
            clock=lambda: self.now,
        )
        path = f"/api/v1/ops/members/{self.seeded.membership.membership_id}"
        body: MutationPayload = {"expectedRevision": 1, "expiresAt": (self.now + timedelta(hours=12)).isoformat()}
        headers = {**self.headers, "X-CSRF-Token": self.receiver_csrf, "Idempotency-Key": str(uuid4())}
        committed = self.receiver.patch(path, json=body, headers=headers)
        self.assertEqual(committed.status_code, 200)
        receipt = ApiReply[MemberView].model_validate_json(committed.content)
        operation_path = f"/api/v1/member-operations/{receipt.meta.operation_id}"
        readable = self.receiver.get(operation_path, params={"orgId": self.org_id})
        self.assertEqual(readable.status_code, 200)
        self.assertEqual(
            ApiReply[CompletedMemberOperation].model_validate_json(readable.content).data.result, receipt.data
        )
        self.update(actor, {"expectedRevision": 1, "actions": ["members.update"]})
        for response in (
            self.receiver.get(operation_path, params={"orgId": self.org_id}),
            self.receiver.patch(path, json=body, headers=headers),
        ):
            self.assertEqual(response.status_code, 404)
            self.assertNotIn("邀请管理员", response.text)
            self.assertNotIn("resources", response.text)
        with self.client() as new_login:
            issued = IdentityStore(self.settings).issue(self.recipient.user_id, self.now)
            login = new_login.post("/api/v1/session/login", json={"credential": issued.credential})
            self.assertEqual(login.status_code, 200)
            result = new_login.get(operation_path, params={"orgId": self.org_id})
            self.assertEqual(result.status_code, 404)
