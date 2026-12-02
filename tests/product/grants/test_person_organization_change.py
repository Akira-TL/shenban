from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from shenban.product.children.models import ConsentView
from shenban.product.errors import ErrorResponse
from shenban.product.grants.models import GrantContext, GrantOperation, GrantView, SaveGrant
from shenban.product.identity import provision_identity
from shenban.product.identity.models import IdentityResponse, IssuedCredential, Role
from shenban.product.organizations.bootstrap import bootstrap_synthetic_organization
from shenban.product.organizations.fixtures.models import DataAction, SyntheticMemberPolicyRequest
from shenban.product.organizations.fixtures.service import install_synthetic_member_policy
from shenban.product.organizations.invitations.evidence import issue_synthetic_invitation_evidence
from shenban.product.organizations.invitations.models import (
    AcceptInvitation,
    CreatedMemberInvitation,
    CreateMemberInvitation,
    InvitationAccepted,
)
from shenban.product.recordings.models import RecordingView, SyntheticRecordingInput
from shenban.product.recordings.stage import stage_synthetic_recording
from shenban.product.responses import ApiReply

from ..recordings.support import RecordingCase
from ..support import ChildFixture, ProductTestCase


@dataclass(frozen=True)
class StagedAudio:
    owner: ChildFixture
    recording: RecordingView
    operation_id: UUID


@dataclass(frozen=True)
class PersonAudioGrantFixture:
    target: StagedAudio
    ungranted: StagedAudio
    org_b: str
    membership_a: str
    membership_b: str
    grant: GrantView
    configure_operation_id: str
    confirm_operation_id: str


class PersonOrganizationChangeCase(ProductTestCase):
    def login(self, issued: IssuedCredential) -> tuple[TestClient, str]:
        client = self.client()
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        response = client.post("/api/v1/session/login", json={"credential": issued.credential})
        self.assertEqual(response.status_code, 200, response.text)
        return client, IdentityResponse.model_validate_json(response.content).meta.csrf_token

    def prepare_organizations(self, expires_at: datetime) -> str:
        self.administrator = provision_identity(self.settings, "H09 合成管理员", (Role.ADMIN,), clock=lambda: self.now)
        self.recipient = provision_identity(self.settings, "H09 合成康复师", (Role.GUARDIAN,), clock=lambda: self.now)
        org_a, org_b = (
            bootstrap_synthetic_organization(
                self.settings, name, self.administrator.user_id, expires_at, uuid4(), clock=lambda: self.now
            ).organization.org_id
            for name in ("H09 合成机构 A", "H09 合成机构 B")
        )
        self.org_id = org_a
        self.sender, self.csrf = self.login(self.administrator)
        self.receiver, self.receiver_csrf = self.login(self.recipient)
        return org_b

    def join(
        self,
        org_id: str,
        therapist_actions: tuple[DataAction, ...] = ("report.read",),
        *,
        expires_at: datetime | None = None,
    ) -> str:
        body = CreateMemberInvitation(
            invitee_contact=f"local_research:{self.recipient.user_id}",
            name="H09 合成康复师",
            role="admin",
            resource_ids=(UUID(org_id),),
            actions=("members.read", "members.invite", "members.update", "audit.read"),
            expires_at=expires_at or self.now + timedelta(hours=1),
        )
        created = self.sender.post(
            "/api/v1/ops/members",
            json=body.model_dump(mode="json", by_alias=True),
            headers={"X-Organization-ID": org_id, "X-CSRF-Token": self.csrf, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(created.status_code, 201, created.text)
        invitation = ApiReply[CreatedMemberInvitation].model_validate_json(created.content).data
        token = parse_qs(urlsplit(invitation.acceptance_path or "").fragment)["token"][0]
        proof = issue_synthetic_invitation_evidence(
            self.settings, self.recipient.user_id, invitation.invitation_id, clock=lambda: self.now
        )
        accepted = self.receiver.post(
            f"/api/v1/invitations/{invitation.invitation_id}/accept",
            json=AcceptInvitation(token=token, identity_proof_ref=proof.identity_proof_ref).model_dump(
                mode="json", by_alias=True
            ),
            headers={"X-CSRF-Token": self.receiver_csrf, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(accepted.status_code, 200, accepted.text)
        membership_id = ApiReply[InvitationAccepted].model_validate_json(accepted.content).data.membership_id
        install_synthetic_member_policy(
            self.settings,
            SyntheticMemberPolicyRequest(
                actor_id=UUID(self.recipient.user_id),
                org_id=UUID(org_id),
                operation_id=uuid4(),
                expected_revision=0,
                enabled=True,
                therapist_actions=therapist_actions,
            ),
            clock=lambda: self.now,
        )
        changed = self.sender.patch(
            f"/api/v1/ops/members/{membership_id}",
            json={"expectedRevision": 1, "role": "therapist", "actions": list(therapist_actions)},
            headers={"X-Organization-ID": org_id, "X-CSRF-Token": self.csrf, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(changed.status_code, 200, changed.text)
        return membership_id

    def stage_audio(self, owner: ChildFixture, duration_ms: int, expires_at: datetime) -> StagedAudio:
        operation_id = uuid4()
        path = self.root / f"{operation_id}.wav"
        RecordingCase.write_wave(path, duration_ms)
        request = SyntheticRecordingInput(
            input_path=path,
            child_id=UUID(owner.child.child_id),
            actor_id=UUID(owner.actor_id),
            purpose="service",
            retention_until=expires_at,
            operation_id=operation_id,
        )
        try:
            recording = stage_synthetic_recording(self.settings, request, clock=lambda: self.now)
        finally:
            path.unlink()
        return StagedAudio(owner, recording, operation_id)

    def save_audio_grant(
        self, target: StagedAudio, org_id: str, status: Literal["configured", "active"], revision: int
    ) -> tuple[GrantView, str]:
        recording = target.recording
        body = SaveGrant(
            subject_type="person",
            scopes=("audio.read",),
            purposes=("service",),
            consent_id=UUID(recording.consent_ids[0]),
            expires_at=recording.retention_until,
            status=status,
            expected_revision=revision,
            org_id=UUID(org_id),
        )
        operation_id = str(uuid4())
        response = target.owner.client.put(
            f"/api/v1/children/{recording.child_id}/grants/{self.recipient.user_id}",
            json=body.model_dump(mode="json", by_alias=True),
            headers=target.owner.headers(operation_id),
        )
        self.assertEqual(response.status_code, 200, response.text)
        return ApiReply[GrantView].model_validate_json(response.content).data, operation_id

    def prepare_audio_change(self) -> PersonAudioGrantFixture:
        expires_at = self.now + timedelta(days=1)
        org_b = self.prepare_organizations(expires_at)
        actions: tuple[DataAction, ...] = ("report.read", "audio.read")
        membership_a = self.join(self.org_id, actions, expires_at=expires_at)
        membership_b = self.join(org_b, actions, expires_at=expires_at)
        target = self.stage_audio(self.registered_child(), 1000, expires_at)
        ungranted = self.stage_audio(self.registered_child(), 1200, expires_at)
        configured, configure_operation_id = self.save_audio_grant(target, self.org_id, "configured", 0)
        grant, confirm_operation_id = self.save_audio_grant(target, self.org_id, "active", configured.revision)
        return PersonAudioGrantFixture(
            target, ungranted, org_b, membership_a, membership_b, grant, configure_operation_id, confirm_operation_id
        )


class PersonOrganizationChangeTests(PersonOrganizationChangeCase):
    def test_explicit_new_organization_context_keeps_old_fact_until_a_separate_save_and_confirmation(self) -> None:
        owner = self.registered_child()
        new_org = self.prepare_organizations(self.now + timedelta(days=1))
        self.join(self.org_id)
        new_membership = self.join(new_org)
        listed = owner.client.get(f"/api/v1/children/{owner.child.child_id}/consents")
        self.assertEqual(listed.status_code, 200, listed.text)
        consents = ApiReply[tuple[ConsentView, ...]].model_validate_json(listed.content).data
        service = next(item for item in consents if item.purpose == "service")
        body = SaveGrant(
            subject_type="person",
            scopes=("report.read",),
            purposes=("service",),
            consent_id=UUID(service.consent_id),
            expires_at=self.now + timedelta(minutes=30),
            status="configured",
            expected_revision=0,
            org_id=UUID(self.org_id),
        )
        path = f"/api/v1/children/{owner.child.child_id}/grants/{self.recipient.user_id}"
        previous = body
        original_operation = ""
        first_grant: GrantView | None = None
        for revision, org_id, status in (
            (0, self.org_id, "configured"),
            (1, self.org_id, "active"),
            (2, new_org, "configured"),
            (3, new_org, "active"),
        ):
            if revision == 2:
                context_response = owner.client.get(
                    f"/api/v1/children/{owner.child.child_id}/grant-context",
                    params={"subjectType": "person", "subjectId": self.recipient.user_id, "orgId": new_org},
                )
                self.assertEqual(context_response.status_code, 200, context_response.text)
                context = ApiReply[GrantContext].model_validate_json(context_response.content).data
                self.assertEqual(context.policy.subject.org_id, new_org)
                self.assertEqual(context.policy.subject.membership_id, new_membership)
                self.assertIsNotNone(context.current_grant)
                if context.current_grant is not None:
                    self.assertEqual(context.current_grant.org_id, self.org_id)
                    self.assertEqual(context.current_grant.effective_status, "active")
            key = str(uuid4())
            previous = previous.model_copy(
                update={"org_id": UUID(org_id), "status": status, "expected_revision": revision}
            )
            saved = owner.client.put(
                path, json=previous.model_dump(mode="json", by_alias=True), headers=owner.headers(key)
            )
            self.assertEqual(saved.status_code, 200, saved.text)
            value = ApiReply[GrantView].model_validate_json(saved.content).data
            self.assertEqual(value.org_id, org_id)
            self.assertEqual(value.revision, revision + 1)
            if first_grant is None:
                first_grant = value
            self.assertEqual(value.grant_id, first_grant.grant_id)
            if revision == 1:
                original_operation = key
            if revision == 2:
                self.assertEqual(value.status, "configured")
                self.assertIsNone(value.authorization)
                self.assertEqual(value.effective_scopes, ())
                self.assertTrue(value.needs_confirmation)
            if revision == 3:
                self.assertEqual(value.status, "active")
                self.assertIsNotNone(value.authorization)
                if value.authorization is not None:
                    self.assertEqual(value.authorization.org_id, new_org)
        historical = owner.client.get(
            f"/api/v1/children/{owner.child.child_id}/grant-operations/{original_operation}",
            params={"subjectType": "person", "subjectId": self.recipient.user_id},
        )
        self.assertEqual(historical.status_code, 200, historical.text)
        original = ApiReply[GrantOperation].model_validate_json(historical.content).data.result
        self.assertEqual(original.org_id, self.org_id)
        current = owner.client.get(path, params={"subjectType": "person"})
        self.assertEqual(current.status_code, 200, current.text)
        self.assertEqual(ApiReply[GrantView].model_validate_json(current.content).data.org_id, new_org)

    def test_original_audio_follows_explicit_person_organization_change(self) -> None:
        fixture = self.prepare_audio_change()
        target, ungranted = fixture.target, fixture.ungranted
        source = target.owner.client.get(target.recording.media_path)
        control = ungranted.owner.client.get(ungranted.recording.media_path)
        for response, audio in ((source, target), (control, ungranted)):
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["content-type"], "audio/wav")
            self.assertEqual(len(response.content), audio.recording.byte_size)
            self.assertTrue(response.content.startswith(b"RIFF"))
        self.assertNotEqual(source.content, control.content)

        def assert_access(allowed_org: str | None) -> None:
            for org_id in (self.org_id, fixture.org_b):
                headers = {"X-Organization-ID": org_id}
                with self.subTest(org_id=org_id, allowed_org=allowed_org):
                    response = self.receiver.get(target.recording.media_path, headers=headers)
                    if org_id == allowed_org:
                        self.assertEqual(response.status_code, 200)
                        self.assertEqual(response.headers["content-type"], "audio/wav")
                        self.assertEqual(response.content, source.content)
                    else:
                        self.assertEqual(response.status_code, 403)
                        self.assertEqual(ErrorResponse.model_validate_json(response.content).error.code, "GRANT_DENIED")
                    denied = self.receiver.get(ungranted.recording.media_path, headers=headers)
                    self.assertEqual(denied.status_code, 403)
                    self.assertEqual(ErrorResponse.model_validate_json(denied.content).error.code, "GRANT_DENIED")

        context_response = target.owner.client.get(
            f"/api/v1/children/{target.recording.child_id}/grant-context",
            params={"subjectType": "person", "subjectId": self.recipient.user_id, "orgId": fixture.org_b},
        )
        self.assertEqual(context_response.status_code, 200, context_response.text)
        context = ApiReply[GrantContext].model_validate_json(context_response.content).data
        self.assertEqual(context.policy.subject.membership_id, fixture.membership_b)
        self.assertIn("audio.read", context.policy.scopes)
        self.assertEqual(context.current_grant, fixture.grant)
        assert_access(self.org_id)

        pending, _ = self.save_audio_grant(target, fixture.org_b, "configured", fixture.grant.revision)
        self.assertEqual(
            (pending.grant_id, pending.org_id, pending.status), (fixture.grant.grant_id, fixture.org_b, "configured")
        )
        self.assertTrue(pending.needs_confirmation)
        assert_access(None)

        active, _ = self.save_audio_grant(target, fixture.org_b, "active", pending.revision)
        self.assertEqual(
            (active.grant_id, active.org_id, active.status), (fixture.grant.grant_id, fixture.org_b, "active")
        )
        assert_access(fixture.org_b)
