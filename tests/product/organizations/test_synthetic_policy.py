import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Required, TypedDict
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from pydantic import ValidationError

from shenban.product.audits.models import AuditView
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.identity import provision_identity
from shenban.product.identity.models import IdentityResponse, LoginRequest, Role
from shenban.product.organizations.bootstrap import bootstrap_synthetic_organization
from shenban.product.organizations.fixtures.models import (
    DataAction,
    SyntheticMemberPolicyRequest,
    SyntheticPolicyInstallation,
    SyntheticPolicySnapshot,
)
from shenban.product.organizations.fixtures.service import install_synthetic_member_policy, read_synthetic_member_policy
from shenban.product.organizations.invitations.evidence import issue_synthetic_invitation_evidence
from shenban.product.organizations.invitations.models import (
    AcceptInvitation,
    CreatedMemberInvitation,
    CreateMemberInvitation,
    InvitationAccepted,
    InvitationAssignment,
    MemberInvitationContext,
)
from shenban.product.organizations.invitations.policy import MemberInvitationAuthority
from shenban.product.organizations.members.models import MemberRole, MemberView
from shenban.product.responses import ApiReply

from ..support import ProductTestCase


class MemberPatch(TypedDict, total=False):
    expectedRevision: Required[int]
    actions: list[str]
    resourceIds: list[str]
    status: str


class SyntheticMemberPolicyTests(ProductTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.now = datetime.now(UTC)
        self.owner = provision_identity(self.settings, "政策初始管理员", (Role.ADMIN,), clock=lambda: self.now)
        self.installer = provision_identity(self.settings, "已接受政策管理员", (Role.GUARDIAN,), clock=lambda: self.now)
        self.seeded = bootstrap_synthetic_organization(
            self.settings,
            "显式政策测试机构",
            self.owner.user_id,
            self.now + timedelta(days=1),
            uuid4(),
            clock=lambda: self.now,
        )
        self.org_id = self.seeded.organization.org_id
        self.sender, self.receiver = self.client(), self.client()
        for client, issued in ((self.sender, self.owner), (self.receiver, self.installer)):
            client.__enter__()
            self.addCleanup(client.__exit__, None, None, None)
            login = client.post(
                "/api/v1/session/login", json=LoginRequest(credential=issued.credential).model_dump(by_alias=True)
            )
            self.assertEqual(login.status_code, 200)
        self.csrf = IdentityResponse.model_validate_json(self.sender.get("/api/v1/me").content).meta.csrf_token
        self.administrator = self.invite_and_accept(
            self.installer.user_id,
            self.receiver,
            "admin",
            (
                "members.read",
                "members.invite",
                "members.update",
                "audit.read",
            ),
        )

    def invite_and_accept(
        self, user_id: str, receiver: TestClient, role: MemberRole, actions: tuple[str, ...]
    ) -> MemberView:
        body = CreateMemberInvitation(
            invitee_contact=f"local_research:{user_id}",
            name="显式受邀成员",
            role=role,
            resource_ids=(UUID(self.org_id),),
            actions=actions,
            expires_at=self.now + timedelta(hours=1),
        )
        created = self.sender.post(
            "/api/v1/ops/members",
            json=body.model_dump(mode="json", by_alias=True),
            headers={"X-Organization-ID": self.org_id, "X-CSRF-Token": self.csrf, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(created.status_code, 201)
        invitation = ApiReply[CreatedMemberInvitation].model_validate_json(created.content).data
        token = parse_qs(urlsplit(invitation.acceptance_path or "").fragment)["token"][0]
        evidence = issue_synthetic_invitation_evidence(
            self.settings, user_id, invitation.invitation_id, clock=lambda: self.now
        )
        csrf = IdentityResponse.model_validate_json(receiver.get("/api/v1/me").content).meta.csrf_token
        accepted = receiver.post(
            f"/api/v1/invitations/{invitation.invitation_id}/accept",
            json=AcceptInvitation(token=token, identity_proof_ref=evidence.identity_proof_ref).model_dump(
                mode="json",
                by_alias=True,
            ),
            headers={"X-CSRF-Token": csrf, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(accepted.status_code, 200)
        membership_id = ApiReply[InvitationAccepted].model_validate_json(accepted.content).data.membership_id
        result = self.sender.get(
            f"/api/v1/ops/members/{membership_id}",
            headers={"X-Organization-ID": self.org_id},
        )
        self.assertEqual(result.status_code, 200)
        return ApiReply[MemberView].model_validate_json(result.content).data

    def request(
        self,
        *,
        expected_revision: int = 0,
        operation_id: UUID | None = None,
        therapist_actions: tuple[DataAction, ...] = (
            "report.read",
            "plan.read",
            "plan.write",
            "progress.read",
            "audio.read",
        ),
    ) -> SyntheticMemberPolicyRequest:
        return SyntheticMemberPolicyRequest(
            actor_id=UUID(self.installer.user_id),
            org_id=UUID(self.org_id),
            operation_id=operation_id or uuid4(),
            expected_revision=expected_revision,
            enabled=True,
            therapist_actions=therapist_actions,
            teacher_actions=("report.read", "plan.read", "progress.read"),
            collaborator_actions=("report.read", "plan.read", "progress.read"),
        )

    def context(self, client: TestClient | None = None) -> MemberInvitationContext:
        response = (client or self.sender).get(
            "/api/v1/ops/member-invitations/context",
            headers={"X-Organization-ID": self.org_id},
        )
        self.assertEqual(response.status_code, 200)
        return ApiReply[MemberInvitationContext].model_validate_json(response.content).data

    def install(self, request: SyntheticMemberPolicyRequest | None = None) -> SyntheticPolicySnapshot:
        return install_synthetic_member_policy(self.settings, request or self.request(), clock=lambda: self.now)

    def patch(self, member: MemberView, body: MemberPatch, expected_status: int = 200) -> MemberView:
        response = self.sender.patch(
            f"/api/v1/ops/members/{member.membership_id}",
            json=body,
            headers={"X-Organization-ID": self.org_id, "X-CSRF-Token": self.csrf, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(response.status_code, expected_status)
        return ApiReply[MemberView].model_validate_json(response.content).data if expected_status == 200 else member

    def additional_member(self, role: MemberRole, actions: tuple[str, ...]) -> MemberView:
        issued = provision_identity(self.settings, "角色数据动作测试", (Role.GUARDIAN,), clock=lambda: self.now)
        with self.client() as client:
            response = client.post(
                "/api/v1/session/login",
                json=LoginRequest(credential=issued.credential).model_dump(by_alias=True),
            )
            self.assertEqual(response.status_code, 200)
            return self.invite_and_accept(issued.user_id, client, role, actions)

    def test_default_is_unchanged_and_only_explicit_persistent_installation_expands_assignable_actions(self) -> None:
        original = self.context()
        for rule in original.policy.rules:
            self.assertEqual(set(rule.actions), set(self.administrator.actions) if rule.role == "admin" else set())
        request = self.request()
        installed = install_synthetic_member_policy(self.settings, request, clock=lambda: self.now)
        self.assertEqual(installed.installation.revision, 1)
        context = self.context()
        self.assertTrue(context.policy.provisional)
        self.assertIsNone(context.policy.approval_ref)
        self.assertEqual(context.policy.policy_version, installed.installation.policy_version)
        self.assertEqual(
            set(next(rule.actions for rule in context.policy.rules if rule.role == "therapist")),
            {"report.read", "plan.read", "plan.write", "progress.read", "audio.read"},
        )
        with self.client() as restored:
            restored.cookies.update(self.sender.cookies)
            self.assertEqual(self.context(restored).policy, context.policy)

    def test_replaced_policy_cannot_authorize_a_later_assignment_through_a_stale_context(self) -> None:
        install_synthetic_member_policy(self.settings, self.request(), clock=lambda: self.now)
        original = self.context()
        authority = MemberInvitationAuthority(self.settings, lambda: self.now)
        install_synthetic_member_policy(
            self.settings,
            self.request(expected_revision=1, therapist_actions=("report.read",)),
            clock=lambda: self.now,
        )
        with self.assertRaises(ProductError) as rejected:
            authority.authorize(
                original,
                InvitationAssignment(
                    role="therapist",
                    resource_ids=(UUID(self.org_id),),
                    actions=("audio.read",),
                    expires_at=self.now + timedelta(minutes=30),
                ),
                self.now,
            )
        self.assertEqual((rejected.exception.status, rejected.exception.code), (409, "STATE_TRANSITION_INVALID"))

    def test_idempotency_cas_history_and_minimal_audit_do_not_rewrite_old_facts(self) -> None:
        args = (self.settings, UUID(self.installer.user_id), UUID(self.org_id))
        self.assertIsNone(read_synthetic_member_policy(*args, clock=lambda: self.now))
        request = self.request()
        first = self.install(request)
        self.assertEqual(self.install(request), first)
        second = self.install(self.request(expected_revision=1, therapist_actions=("report.read",)))
        self.assertEqual(second.installation.revision, 2)
        self.assertEqual(self.install(request), first)
        self.assertEqual(read_synthetic_member_policy(*args, revision=1, clock=lambda: self.now), first)
        self.assertEqual(read_synthetic_member_policy(*args, clock=lambda: self.now), second)
        with self.assertRaises(ProductError) as mismatch:
            self.install(self.request(operation_id=request.operation_id, therapist_actions=("report.read",)))
        self.assertEqual(mismatch.exception.code, "IDEMPOTENCY_MISMATCH")
        with self.assertRaises(ProductError) as conflict:
            self.install(self.request())
        self.assertEqual((conflict.exception.code, conflict.exception.current_revision), ("REVISION_CONFLICT", 2))
        response = self.sender.get("/api/v1/audit-events", headers={"X-Organization-ID": self.org_id})
        events = ApiReply[tuple[AuditView, ...]].model_validate_json(response.content).data
        installed = tuple(event for event in events if event.action == "synthetic_member_policy.installed")
        self.assertEqual(len(installed), 2)
        self.assertEqual({event.diff.revision for event in installed}, {1, 2})
        for event in installed:
            self.assertEqual((event.actor_id, event.resource_id), (self.installer.user_id, self.org_id))
            self.assertEqual(event.diff.fields, ("policyVersion", "rules"))
            self.assertIsNone(event.purpose)

    def test_policy_changes_only_the_upper_bound_then_real_api_explicitly_assigns_actions(self) -> None:
        therapist = self.additional_member("therapist", ())
        self.install()
        response = self.sender.get(
            f"/api/v1/ops/members/{therapist.membership_id}",
            headers={"X-Organization-ID": self.org_id},
        )
        self.assertEqual(ApiReply[MemberView].model_validate_json(response.content).data, therapist)
        assigned = self.patch(
            therapist,
            {
                "expectedRevision": 1,
                "actions": [
                    "report.read",
                    "plan.read",
                    "plan.write",
                    "progress.read",
                    "audio.read",
                ],
            },
        )
        self.assertEqual(
            set(assigned.actions), {"report.read", "plan.read", "plan.write", "progress.read", "audio.read"}
        )
        self.assertEqual(assigned.resources, (self.org_id,))
        teacher = self.additional_member("teacher", ("report.read", "plan.read", "progress.read"))
        self.patch(teacher, {"expectedRevision": 1, "actions": ["audio.read"]}, 403)
        bad_roles: tuple[tuple[MemberRole, tuple[str, ...]], ...] = (
            ("collaborator", ("plan.write",)),
            ("admin", ("audio.read",)),
            ("algorithm", ("report.read",)),
        )
        for role, actions in bad_roles:
            body = CreateMemberInvitation(
                invitee_contact=f"local_research:{self.installer.user_id}",
                name="范围拒绝",
                role=role,
                resource_ids=(UUID(self.org_id),),
                actions=actions,
                expires_at=self.now + timedelta(hours=1),
            )
            result = self.sender.post(
                "/api/v1/ops/members",
                json=body.model_dump(mode="json", by_alias=True),
                headers={"X-Organization-ID": self.org_id, "X-CSRF-Token": self.csrf, "Idempotency-Key": str(uuid4())},
            )
            self.assertEqual(result.status_code, 403)

    def test_only_current_accepted_admin_with_root_and_update_can_install(self) -> None:
        stranger = provision_identity(self.settings, "只有管理员标签", (Role.ADMIN,), clock=lambda: self.now)
        for actor_id in (self.owner.user_id, stranger.user_id):
            request = SyntheticMemberPolicyRequest(
                actor_id=UUID(actor_id),
                org_id=UUID(self.org_id),
                operation_id=uuid4(),
                expected_revision=0,
                enabled=True,
            )
            with self.assertRaises(ProductError) as denied:
                self.install(request)
            self.assertEqual(denied.exception.status, 403)
        installed_request = self.request()
        self.install(installed_request)
        for body in (
            MemberPatch(expectedRevision=1, actions=["members.read"]),
            MemberPatch(expectedRevision=2, actions=list(self.administrator.actions), resourceIds=[]),
        ):
            self.administrator = self.patch(self.administrator, body)
            with self.assertRaises(ProductError) as denied:
                self.install(installed_request)
            self.assertEqual(denied.exception.status, 403)

    def test_foreign_org_closed_mode_and_expired_membership_are_rejected(self) -> None:
        installed_request = self.request()
        self.install(installed_request)
        other = bootstrap_synthetic_organization(
            self.settings,
            "未安装政策的其他机构",
            self.owner.user_id,
            self.now + timedelta(days=1),
            uuid4(),
            clock=lambda: self.now,
        )
        request = SyntheticMemberPolicyRequest(
            actor_id=UUID(self.installer.user_id),
            org_id=UUID(other.organization.org_id),
            operation_id=uuid4(),
            expected_revision=0,
            enabled=True,
            therapist_actions=("audio.read",),
        )
        with self.assertRaises(ProductError) as foreign:
            self.install(request)
        self.assertEqual(foreign.exception.status, 403)
        with self.assertRaises(ProductError) as closed:
            install_synthetic_member_policy(replace(self.settings, allow_synthetic_data=False), self.request())
        self.assertEqual(closed.exception.status, 403)
        self.now = self.administrator.expires_at
        with self.assertRaises(ProductError) as expired:
            self.install(installed_request)
        self.assertEqual(expired.exception.status, 403)

    def test_history_is_immutable_against_both_update_and_delete(self) -> None:
        snapshot = self.install()
        for statement in (
            "UPDATE product_synthetic_member_policy_history SET policy_json = '{}' WHERE org_id = ?",
            "DELETE FROM product_synthetic_member_policy_history WHERE org_id = ?",
            "UPDATE product_synthetic_member_policy_current SET revision = revision - 1 WHERE org_id = ?",
            "DELETE FROM product_synthetic_member_policy_current WHERE org_id = ?",
        ):
            with self.assertRaises(sqlite3.IntegrityError), connect(self.settings) as connection:
                connection.execute(statement, (self.org_id,))
        self.assertEqual(self.context().policy, snapshot.policy)

    def test_concurrent_same_operation_commits_one_version_and_stale_cas_is_rejected(self) -> None:
        request = self.request()
        with ThreadPoolExecutor(max_workers=4) as executor:
            replies = tuple(executor.map(lambda _: self.install(request), range(4)))
        self.assertTrue(all(reply == replies[0] for reply in replies))
        self.assertEqual(replies[0].installation.revision, 1)
        with self.assertRaises(ProductError) as stale:
            self.install(self.request())
        self.assertEqual(stale.exception.code, "REVISION_CONFLICT")

    def test_cli_is_explicit_idempotent_and_emits_only_safe_metadata(self) -> None:
        operation_id = uuid4()
        command = [
            sys.executable,
            "-m",
            "shenban.product.organizations.fixtures",
            "--database",
            str(self.settings.database_path),
            "--allow-synthetic-data",
            "--actor-id",
            self.installer.user_id,
            "--org-id",
            self.org_id,
            "--operation-id",
            str(operation_id),
            "--expected-revision",
            "0",
            "--therapist-action",
            "audio.read",
            "--therapist-action",
            "collaboration.read",
            "--therapist-action",
            "collaboration.write",
            "--teacher-action",
            "collaboration.read",
            "--collaborator-action",
            "collaboration.read",
            "--collaborator-action",
            "collaboration.write",
        ]
        environment = os.environ.copy()
        environment["PYTHONPATH"] = "src"
        for _ in range(2):
            result = subprocess.run(command, capture_output=True, text=True, env=environment, timeout=20, check=False)
            self.assertEqual(result.returncode, 0, "本机政策命令未成功")
            receipt = SyntheticPolicyInstallation.model_validate_json(result.stdout)
            self.assertEqual((receipt.operation_id, receipt.revision), (operation_id, 1))
            self.assertEqual(result.stderr, "")
            for secret in ("credential", "token", "approvalRef", self.installer.credential):
                self.assertTrue(secret not in result.stdout, "命令输出包含秘密或正式批准引用")
        rules = {rule.role: rule.actions for rule in self.context().policy.rules}
        self.assertEqual(rules["therapist"], ("audio.read", "collaboration.read", "collaboration.write"))
        self.assertEqual(rules["teacher"], ("collaboration.read",))
        self.assertEqual(rules["collaborator"], ("collaboration.read", "collaboration.write"))
        command.remove("--allow-synthetic-data")
        denied = subprocess.run(command, capture_output=True, text=True, env=environment, timeout=20, check=False)
        self.assertNotEqual(denied.returncode, 0)
        self.assertEqual(denied.stdout, "")

    def test_controlled_formal_source_and_bad_activation_are_rejected(self) -> None:
        with connect(self.settings) as connection:
            connection.execute("UPDATE product_organizations SET data_origin = 'real' WHERE org_id = ?", (self.org_id,))
        with self.assertRaises(ProductError) as formal:
            self.install()
        self.assertEqual(formal.exception.status, 403)
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE product_organizations SET data_origin = 'synthetic' WHERE org_id = ?", (self.org_id,)
            )
            connection.execute(
                "UPDATE product_memberships SET activation_ref = ? WHERE membership_id = ?",
                (str(uuid4()), self.administrator.membership_id),
            )
        with self.assertRaises(ProductError) as activation:
            self.install()
        self.assertEqual(activation.exception.code, "STATE_TRANSITION_INVALID")

    def test_request_rejects_role_excess_disabled_mode_or_forged_approval_fields(self) -> None:
        request = self.request()
        for field, value in (
            ("teacherActions", '["audio.read"]'),
            ("collaboratorActions", '["plan.write"]'),
            ("enabled", "false"),
            ("expectedRevision", "true"),
            ("approvalRef", '"fake-approval"'),
        ):
            with self.assertRaises(ValidationError):
                SyntheticMemberPolicyRequest.model_validate_json(
                    request.model_dump_json(by_alias=True)[:-1] + f',"{field}":{value}}}',
                )
