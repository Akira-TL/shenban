import os
import struct
import wave
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal, Required, TypedDict
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from shenban.product.children.models import ConsentPurpose, ConsentView
from shenban.product.grants.models import GrantScope, GrantView, SaveGrant, SubjectType
from shenban.product.identity import provision_identity
from shenban.product.identity.models import IdentityResponse, IssuedCredential, LoginRequest, Role
from shenban.product.organizations.bootstrap import bootstrap_synthetic_organization
from shenban.product.organizations.fixtures.models import SyntheticMemberPolicyRequest
from shenban.product.organizations.fixtures.service import install_synthetic_member_policy
from shenban.product.organizations.invitations.evidence import issue_synthetic_invitation_evidence
from shenban.product.organizations.invitations.models import (
    AcceptInvitation,
    CreatedMemberInvitation,
    CreateMemberInvitation,
    InvitationAccepted,
)
from shenban.product.organizations.members.models import MemberRole, MemberView
from shenban.product.recordings.models import RecordingView, SyntheticRecordingInput
from shenban.product.recordings.stage import stage_synthetic_recording
from shenban.product.responses import ApiReply

from ..support import ProductTestCase


class RecordingCase(ProductTestCase):
    include_model_improvement = False

    def setUp(self) -> None:
        super().setUp()
        self.now = datetime.now(UTC)
        self.settings = replace(self.settings, login_attempts_per_minute=40)
        self.owner = self.registered_child(model_improvement=self.include_model_improvement)
        self.input_path = self.root / "synthetic.wav"
        self.write_wave(self.input_path)

    @staticmethod
    def write_wave(path: Path, duration_ms: int = 1000) -> None:
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "wb") as output, wave.open(output, "wb") as writer:
            writer.setparams((1, 2, 16000, duration_ms * 16, "NONE", "not compressed"))
            cycle = struct.pack("<20h", *([1200] * 20)) + struct.pack("<20h", *([-1200] * 20))
            frames = (cycle * ((duration_ms * 16 + 39) // 40))[: duration_ms * 32]
            writer.writeframes(frames)

    def stage_request(self, purpose: ConsentPurpose = "service") -> SyntheticRecordingInput:
        return SyntheticRecordingInput(
            input_path=self.input_path,
            child_id=UUID(self.owner.child.child_id),
            actor_id=UUID(self.owner.actor_id),
            purpose=purpose,
            retention_until=self.now + timedelta(hours=1),
            operation_id=uuid4(),
        )

    def stage(self, request: SyntheticRecordingInput | None = None) -> RecordingView:
        return stage_synthetic_recording(self.settings, request or self.stage_request(), clock=lambda: self.now)


@dataclass(frozen=True)
class MemberFixture:
    user_id: str
    client: TestClient
    csrf: str
    member: MemberView


class MemberActions(TypedDict, total=False):
    expectedRevision: Required[int]
    actions: list[str]
    resourceIds: list[str]
    status: str


class OrganizationRecordingCase(RecordingCase):
    def setUp(self) -> None:
        super().setUp()
        self.admin = provision_identity(self.settings, "媒体机构初始管理员", (Role.ADMIN,), clock=lambda: self.now)
        self.organization = bootstrap_synthetic_organization(
            self.settings,
            "媒体鉴权测试机构",
            self.admin.user_id,
            self.now + timedelta(days=1),
            uuid4(),
            clock=lambda: self.now,
        ).organization
        self.org_id = self.organization.org_id
        self.admin_client, self.admin_csrf = self.login(self.admin)
        accepted_admin = self.member("admin", ("members.read", "members.invite", "members.update", "audit.read"))
        install_synthetic_member_policy(
            self.settings,
            SyntheticMemberPolicyRequest(
                actor_id=UUID(accepted_admin.user_id),
                org_id=UUID(self.org_id),
                operation_id=uuid4(),
                expected_revision=0,
                enabled=True,
                therapist_actions=("audio.read", "report.read"),
                teacher_actions=("report.read",),
            ),
            clock=lambda: self.now,
        )
        therapist = self.member("therapist", ())
        patched = self.admin_client.patch(
            f"/api/v1/ops/members/{therapist.member.membership_id}",
            json=MemberActions(expectedRevision=1, actions=["audio.read", "report.read"]),
            headers=self.admin_headers(),
        )
        self.assertEqual(patched.status_code, 200)
        self.therapist = MemberFixture(
            therapist.user_id,
            therapist.client,
            therapist.csrf,
            ApiReply[MemberView].model_validate_json(patched.content).data,
        )
        response = self.owner.client.get(f"/api/v1/children/{self.owner.child.child_id}/consents")
        self.assertEqual(response.status_code, 200)
        consents = ApiReply[tuple[ConsentView, ...]].model_validate_json(response.content).data
        self.consent_id = next(item.consent_id for item in consents if item.purpose == "service")

    def admin_headers(self) -> dict[str, str]:
        return {"X-Organization-ID": self.org_id, "X-CSRF-Token": self.admin_csrf, "Idempotency-Key": str(uuid4())}

    def login(self, issued: IssuedCredential) -> tuple[TestClient, str]:
        client = self.client()
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        response = client.post(
            "/api/v1/session/login", json=LoginRequest(credential=issued.credential).model_dump(by_alias=True)
        )
        self.assertEqual(response.status_code, 200)
        return client, IdentityResponse.model_validate_json(response.content).meta.csrf_token

    def member(self, role: MemberRole, actions: tuple[str, ...]) -> MemberFixture:
        issued = provision_identity(self.settings, "媒体成员", (Role.GUARDIAN,), clock=lambda: self.now)
        client, csrf = self.login(issued)
        body = CreateMemberInvitation(
            invitee_contact=f"local_research:{issued.user_id}",
            name="媒体成员",
            role=role,
            actions=actions,
            resource_ids=(UUID(self.org_id),),
            expires_at=self.now + timedelta(hours=1),
        )
        created = self.admin_client.post(
            "/api/v1/ops/members",
            json=body.model_dump(mode="json", by_alias=True),
            headers=self.admin_headers(),
        )
        self.assertEqual(created.status_code, 201)
        invitation = ApiReply[CreatedMemberInvitation].model_validate_json(created.content).data
        token = parse_qs(urlsplit(invitation.acceptance_path or "").fragment)["token"][0]
        proof = issue_synthetic_invitation_evidence(
            self.settings, issued.user_id, invitation.invitation_id, clock=lambda: self.now
        )
        accepted = client.post(
            f"/api/v1/invitations/{invitation.invitation_id}/accept",
            json=AcceptInvitation(token=token, identity_proof_ref=proof.identity_proof_ref).model_dump(
                mode="json", by_alias=True
            ),
            headers={"X-CSRF-Token": csrf, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(accepted.status_code, 200)
        membership_id = ApiReply[InvitationAccepted].model_validate_json(accepted.content).data.membership_id
        response = self.admin_client.get(
            f"/api/v1/ops/members/{membership_id}",
            headers={"X-Organization-ID": self.org_id},
        )
        self.assertEqual(response.status_code, 200)
        return MemberFixture(
            issued.user_id, client, csrf, ApiReply[MemberView].model_validate_json(response.content).data
        )

    def save_grant(
        self,
        revision: int,
        status: Literal["configured", "active", "revoked"],
        *,
        scopes: tuple[GrantScope, ...] = ("audio.read",),
        subject_type: SubjectType = "organization",
        subject_id: str | None = None,
        purposes: tuple[ConsentPurpose, ...] = ("service",),
        expires_at: datetime | None = None,
    ) -> GrantView:
        body = SaveGrant(
            subject_type=subject_type,
            scopes=scopes,
            purposes=purposes,
            consent_id=UUID(self.consent_id),
            expires_at=expires_at or self.now + timedelta(minutes=30),
            status=status,
            expected_revision=revision,
            org_id=UUID(self.org_id),
        )
        response = self.owner.client.put(
            f"/api/v1/children/{self.owner.child.child_id}/grants/{subject_id or self.org_id}",
            json=body.model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(),
        )
        self.assertEqual(response.status_code, 200)
        return ApiReply[GrantView].model_validate_json(response.content).data

    def activate_grant(self) -> GrantView:
        self.save_grant(0, "configured")
        return self.save_grant(1, "active")
