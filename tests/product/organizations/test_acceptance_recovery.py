from dataclasses import dataclass, replace
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from shenban.product.database import connect
from shenban.product.identity import issue_credential
from shenban.product.organizations.invitations.evidence import issue_synthetic_invitation_evidence
from shenban.product.organizations.invitations.models import (
    AcceptInvitation,
    CreatedMemberInvitation,
    InvitationAccepted,
)
from shenban.product.responses import ApiReply

from .support import OrganizationInvitationTestCase


@dataclass(frozen=True)
class AcceptanceFixture:
    invitation: CreatedMemberInvitation
    body: AcceptInvitation
    receipt: InvitationAccepted


class AcceptanceRecoveryTests(OrganizationInvitationTestCase):
    def accepted(self) -> AcceptanceFixture:
        created = self.sender.post(
            "/api/v1/ops/members", json={**self.body, "role": "teacher", "actions": []}, headers=self.headers
        )
        self.assertEqual(created.status_code, 201)
        invitation = CreatedMemberInvitation.model_validate(created.json()["data"])
        self.assertIsNotNone(invitation.acceptance_path)
        token = parse_qs(urlsplit(invitation.acceptance_path or "").fragment)["token"][0]
        proof = issue_synthetic_invitation_evidence(
            self.settings, self.recipient.user_id, invitation.invitation_id, clock=lambda: self.now
        )
        body = AcceptInvitation(token=token, identity_proof_ref=proof.identity_proof_ref)
        response = self.receiver.post(
            f"/api/v1/invitations/{invitation.invitation_id}/accept",
            json=body.model_dump(mode="json", by_alias=True),
            headers={"X-CSRF-Token": self.receiver_csrf, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(response.status_code, 200)
        return AcceptanceFixture(invitation, body, InvitationAccepted.model_validate(response.json()["data"]))

    @staticmethod
    def path(value: AcceptanceFixture, operation_id: str | None = None) -> str:
        return f"/api/v1/invitation-acceptance-operations/{operation_id or value.receipt.operation_id}"

    def test_personal_acceptance_survives_app_restart_and_expired_verification_without_member_read(self) -> None:
        value = self.accepted()
        self.assertEqual(
            self.receiver.get("/api/v1/ops/members", headers={"X-Organization-ID": self.org_id}).status_code, 403
        )
        self.now += timedelta(minutes=31)
        with self.client() as restored:
            restored.cookies.update(self.receiver.cookies)
            response = restored.get(self.path(value), params={"invitationId": value.invitation.invitation_id})
        self.assertEqual(response.status_code, 200)
        reply = ApiReply[InvitationAccepted].model_validate(response.json())
        self.assertEqual(reply.data, value.receipt)
        self.assertEqual(reply.meta.operation_id, value.receipt.operation_id)
        self.assertEqual(reply.meta.revision, 2)
        self.assertEqual(reply.meta.server_time, self.now)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            set(response.json()["data"]),
            {
                "invitationId",
                "membershipId",
                "targetType",
                "targetId",
                "acceptedBy",
                "status",
                "acceptedAt",
                "operationId",
                "invitationRevision",
                "dataOrigin",
            },
        )

    def test_original_and_alias_operations_recover_their_own_receipts(self) -> None:
        value = self.accepted()
        alias = str(uuid4())
        repeated = self.receiver.post(
            f"/api/v1/invitations/{value.invitation.invitation_id}/accept",
            json=value.body.model_dump(mode="json", by_alias=True),
            headers={"X-CSRF-Token": self.receiver_csrf, "Idempotency-Key": alias},
        )
        self.assertEqual(repeated.status_code, 200)
        with self.client() as restored:
            restored.cookies.update(self.receiver.cookies)
            for operation_id in (value.receipt.operation_id, alias):
                response = restored.get(
                    self.path(value, operation_id), params={"invitationId": value.invitation.invitation_id}
                )
                self.assertEqual(response.status_code, 200)
                reply = ApiReply[InvitationAccepted].model_validate(response.json())
                self.assertEqual(reply.data.operation_id, operation_id)
                self.assertEqual(reply.meta.operation_id, operation_id)
                self.assertEqual(reply.data.membership_id, value.receipt.membership_id)
                self.assertEqual(reply.data.accepted_at, value.receipt.accepted_at)
        self.assertEqual(len(self.receiver.get("/api/v1/me").json()["data"]["memberships"]), 1)

    def test_other_admin_wrong_invitation_and_nonaccept_operation_are_hidden(self) -> None:
        value = self.accepted()
        self.assertEqual(
            self.sender.get(self.path(value), params={"invitationId": value.invitation.invitation_id}).status_code,
            404,
        )
        self.assertEqual(self.receiver.get(self.path(value), params={"invitationId": str(uuid4())}).status_code, 404)
        self.assertEqual(
            self.receiver.get(
                self.path(value, str(uuid4())), params={"invitationId": value.invitation.invitation_id}
            ).status_code,
            404,
        )
        self.assertEqual(
            self.sender.get(
                self.path(value, self.key), params={"invitationId": value.invitation.invitation_id}
            ).status_code,
            404,
        )
        with self.client() as anonymous:
            self.assertEqual(
                anonymous.get(self.path(value), params={"invitationId": value.invitation.invitation_id}).status_code,
                401,
            )

    def test_suspension_revokes_old_cookie_but_new_login_can_read_fact_without_restoring_membership(self) -> None:
        value = self.accepted()
        suspended = self.sender.patch(
            f"/api/v1/ops/members/{value.receipt.membership_id}",
            json={"expectedRevision": 1, "status": "suspended"},
            headers={**self.headers, "Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(suspended.status_code, 200)
        self.assertEqual(
            self.receiver.get(self.path(value), params={"invitationId": value.invitation.invitation_id}).status_code,
            401,
        )
        fresh = issue_credential(self.settings, self.recipient.user_id, clock=lambda: self.now)
        with self.client() as signed_in:
            self.assertEqual(
                signed_in.post("/api/v1/session/login", json={"credential": fresh.credential}).status_code, 200
            )
            response = signed_in.get(self.path(value), params={"invitationId": value.invitation.invitation_id})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(InvitationAccepted.model_validate(response.json()["data"]), value.receipt)
            memberships = signed_in.get("/api/v1/me").json()["data"]["memberships"]
            self.assertEqual(len(memberships), 1)
            self.assertEqual(memberships[0]["status"], "suspended")
            self.assertEqual(memberships[0]["revision"], 2)
            self.assertEqual(
                signed_in.get("/api/v1/ops/members", headers={"X-Organization-ID": self.org_id}).status_code, 403
            )

    def test_subject_replacement_cannot_read_original_acceptance(self) -> None:
        value = self.accepted()
        replaced_subject = str(uuid4())
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE identity_users SET identity_subject = ? WHERE user_id = ?",
                (replaced_subject, self.recipient.user_id),
            )
        current = self.receiver.get("/api/v1/me")
        self.assertEqual(current.status_code, 200)
        self.assertEqual(current.json()["data"]["identitySubject"], replaced_subject)
        response = self.receiver.get(self.path(value), params={"invitationId": value.invitation.invitation_id})
        self.assertEqual(response.status_code, 404)

    def test_disabling_test_data_hides_acceptance_from_a_fresh_application(self) -> None:
        value = self.accepted()
        self.settings = replace(self.settings, allow_synthetic_data=False)
        with self.client() as formal:
            formal.cookies.update(self.receiver.cookies)
            response = formal.get(self.path(value), params={"invitationId": value.invitation.invitation_id})
            self.assertEqual(response.status_code, 404)

    def test_repeated_invitation_query_is_rejected_even_when_values_match(self) -> None:
        value = self.accepted()
        response = self.receiver.get(
            self.path(value),
            params=[("invitationId", value.invitation.invitation_id), ("invitationId", value.invitation.invitation_id)],
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["fieldErrors"][0]["field"], "invitationId")

    def test_organization_source_mismatch_hides_the_stored_acceptance(self) -> None:
        value = self.accepted()
        with connect(self.settings) as connection:
            connection.execute("UPDATE product_organizations SET data_origin = 'real' WHERE org_id = ?", (self.org_id,))
        response = self.receiver.get(self.path(value), params={"invitationId": value.invitation.invitation_id})
        self.assertEqual(response.status_code, 404)
