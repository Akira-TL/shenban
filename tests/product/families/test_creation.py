import sqlite3
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict

from shenban.product.database import connect
from shenban.product.families.invitations.models import PreparedFamilyInvitee
from shenban.product.families.invitations.resources import (
    CreatedFamilyInvitation,
    FamilyInvitationOperation,
    FamilyInvitationView,
)
from shenban.product.identity import provision_identity
from shenban.product.identity.models import Role
from shenban.product.invitations.keys import InvitationKeys
from shenban.product.responses import ApiReply

from .creation_support import CreationCounts, FamilyCreationCase


class CreatorFactProjection(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)
    createdBy: str


class FamilyInvitationCreationTests(FamilyCreationCase):
    def test_created_by_is_the_actual_immutable_creator_fact_in_view_receipt_and_database(self) -> None:
        response = self.family.post(
            "/api/v1/family-invitations",
            json=self.body().model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(),
        )
        self.assertEqual(response.status_code, 201, response.text)
        projected = ApiReply[CreatorFactProjection].model_validate_json(response.content)
        self.assertEqual(projected.data.createdBy, self.owner.actor_id)
        created = ApiReply[CreatedFamilyInvitation].model_validate_json(response.content)
        for path in (
            self.path(f"family-invitations/{created.data.invitation_id}"),
            self.path("family-invitations"),
            self.path(f"family-invitation-operations/{created.meta.operation_id}"),
        ):
            current = self.family.get(path)
            self.assertEqual(current.status_code, 200, current.text)
            self.assert_public(current.text)
            if "family-invitation-operations/" in path:
                actor = ApiReply[FamilyInvitationOperation].model_validate_json(current.content).data.result.created_by
            elif path.endswith("/family-invitations"):
                actor = (
                    ApiReply[tuple[FamilyInvitationView, ...]].model_validate_json(current.content).data[0].created_by
                )
            else:
                actor = ApiReply[FamilyInvitationView].model_validate_json(current.content).data.created_by
            self.assertEqual(actor, self.owner.actor_id)
        with connect(self.settings) as connection:
            row = connection.execute(
                "SELECT created_by FROM product_family_invitations WHERE invitation_id = ?",
                (created.data.invitation_id,),
            ).fetchone()
            self.assertEqual(row[0], self.owner.actor_id)
            operation = connection.execute(
                "SELECT result_json FROM product_family_invitation_operations WHERE operation_id = ?",
                (created.meta.operation_id,),
            ).fetchone()
            self.assertEqual(CreatorFactProjection.model_validate_json(operation[0]).createdBy, self.owner.actor_id)
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    "UPDATE product_family_invitations SET created_by = ? WHERE invitation_id = ?",
                    (self.receiver.user_id, created.data.invitation_id),
                )

    def test_creation_returns_a_persisted_invitation_not_an_active_relationship(self) -> None:
        body = self.body()
        response = self.family.post(
            "/api/v1/family-invitations",
            json=body.model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(),
        )
        self.assertEqual(response.status_code, 201, response.text)
        reply = ApiReply[CreatedFamilyInvitation].model_validate_json(response.content)
        self.assertEqual(
            (reply.data.status, reply.data.delivery_status, reply.data.revision), ("invited", "not_sent", 1)
        )
        self.assertEqual(reply.data.child_id, self.owner.child.child_id)
        self.assertIsNotNone(reply.data.acceptance_path)
        link = urlsplit(reply.data.acceptance_path or "")
        self.assertEqual((link.scheme, link.netloc, link.path, link.query), ("", "", "/invitations/accept", ""))
        fragment = parse_qs(link.fragment)
        self.assertEqual(set(fragment), {"invitationId", "token"})
        current = self.family.get(self.path(f"family-invitations/{reply.data.invitation_id}"))
        self.assertEqual(current.status_code, 200, current.text)
        view = ApiReply[FamilyInvitationView].model_validate_json(current.content).data
        self.assertEqual(view.invitation_id, reply.data.invitation_id)
        self.assertEqual(view.scopes, ("progress.read",))
        self.assertEqual(view.policy_digest, body.policy_digest)
        self.assertEqual(reply.data.policy_version, body.policy_version)
        self.assert_public(response.text)
        self.assert_public(current.text)
        self.assertNotIn(body.invitee_contact, response.text)
        self.assertEqual(self.counts(), CreationCounts(1, 1, 1, 1, 1, 1, 0))
        with connect(self.settings) as connection:
            row = connection.execute(
                "SELECT token_digest, prepared_json FROM product_family_invitations WHERE invitation_id = ?",
                (reply.data.invitation_id,),
            ).fetchone()
            self.assertEqual(row[0], InvitationKeys.token_digest(fragment["token"][0]))
            self.assertNotIn(fragment["token"][0], str(row[1]))
            self.assertNotIn(body.invitee_contact, str(row[1]))
            prepared = PreparedFamilyInvitee.model_validate_json(row[1])
            relationship = connection.execute(
                "SELECT relationship_id, revision FROM guardian_children WHERE guardian_id = ? AND child_id = ?",
                (self.owner.actor_id, self.owner.child.child_id),
            ).fetchone()
            self.assertEqual(
                (str(prepared.binding.owner.relationship_id), prepared.binding.owner.relationship_revision),
                (str(relationship[0]), int(relationship[1])),
            )

    def test_same_key_replay_has_original_fact_and_only_one_atomic_event_set(self) -> None:
        key, body = str(uuid4()), self.body()
        first = self.create_invitation(body, key)
        before = list(self.network.calls)
        self.now += timedelta(seconds=1)
        replay = self.create_invitation(body, key)
        self.assertEqual(replay.data, first.data)
        self.assertEqual(replay.meta.operation_id, first.meta.operation_id)
        self.assertNotEqual(replay.meta.request_id, first.meta.request_id)
        self.assertGreater(replay.meta.server_time, first.meta.server_time)
        self.assertEqual(self.network.calls, before)
        self.assertEqual(self.counts(), CreationCounts(1, 1, 1, 1, 1, 1, 0))
        response = self.family.get(self.path(f"family-invitation-operations/{first.meta.operation_id}"))
        self.assertEqual(response.status_code, 200, response.text)
        receipt = ApiReply[FamilyInvitationOperation].model_validate_json(response.content)
        self.assertEqual(receipt.data.result.invitation_id, first.data.invitation_id)
        self.assert_public(response.text)
        self.assertNotIn("acceptancePath", response.text)

    def test_complete_request_binding_rejects_different_name_expiry_contact_or_child(self) -> None:
        body, key = self.body(), str(uuid4())
        self.create_invitation(body, key)
        another = self.another_child()
        for changed in (
            body.model_copy(update={"name": "变更称呼"}),
            body.model_copy(update={"expires_at": body.expires_at + timedelta(minutes=1)}),
            body.model_copy(update={"invitee_contact": f"local_research:{uuid4()}"}),
            body.model_copy(update={"child_id": UUID(another.child_id)}),
        ):
            with self.subTest(changed=changed):
                response = self.family.post(
                    "/api/v1/family-invitations",
                    json=changed.model_dump(mode="json", by_alias=True),
                    headers=self.owner.headers(key),
                )
                self.assertEqual(response.status_code, 409, response.text)
                self.assertIn("IDEMPOTENCY_MISMATCH", response.text)
        self.assertEqual(self.counts().invitations, 1)
        self.assertEqual(self.counts().operations, 1)

    def test_same_canonical_recipient_cannot_have_two_pending_invitations(self) -> None:
        first = self.create_invitation(self.body())
        response = self.family.post(
            "/api/v1/family-invitations",
            json=self.body(name="另一称呼").model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(),
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.counts(), CreationCounts(1, 1, 1, 1, 1, 1, 0))
        current = self.family.get(self.path(f"family-invitations/{first.data.invitation_id}"))
        self.assertEqual(current.status_code, 200)

    def test_policy_versions_and_operation_receipts_are_immutable_and_transactional(self) -> None:
        first = self.create_invitation(self.body())
        receiver = provision_identity(self.settings, "第二受控收件人", (Role.GUARDIAN,), clock=self.clock)
        self.network.actions = ()
        response = self.family.post(
            "/api/v1/family-invitations",
            json=self.body(receiver_id=receiver.user_id).model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(),
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.counts(), CreationCounts(1, 1, 1, 1, 1, 1, 0))
        with connect(self.settings) as connection:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("DELETE FROM product_family_invitation_policies")
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("UPDATE product_family_invitation_operations SET result_json = '{}' ")
        self.assertIsNotNone(first.meta.operation_id)

    def test_write_response_time_is_after_the_real_invitation_commit(self) -> None:
        self.advancing = True
        created = self.create_invitation(self.body())
        self.assertGreaterEqual(created.meta.server_time, created.data.updated_at)
        current = self.family.get(self.path(f"family-invitations/{created.data.invitation_id}"))
        self.assertEqual(current.status_code, 200, current.text)
        committed = ApiReply[FamilyInvitationView].model_validate_json(current.content)
        self.assertEqual(created.data.updated_at, committed.data.updated_at)
        self.assertGreaterEqual(created.meta.server_time, committed.data.updated_at)

    def test_invalid_fields_or_missing_write_protection_do_not_persist_any_invitation(self) -> None:
        body = self.body()
        for changed in (
            body.model_copy(update={"name": " "}),
            body.model_copy(update={"invitee_contact": "bad\ncontact"}),
            body.model_copy(update={"role": "primary"}),
            body.model_copy(update={"expires_at": self.now}),
        ):
            with self.subTest(changed=changed):
                response = self.family.post(
                    "/api/v1/family-invitations",
                    json=changed.model_dump(mode="json", by_alias=True),
                    headers=self.owner.headers(),
                )
                self.assertEqual(response.status_code, 422, response.text)
        missing_key = self.family.post(
            "/api/v1/family-invitations",
            json=body.model_dump(mode="json", by_alias=True),
            headers={"X-CSRF-Token": self.owner.csrf},
        )
        self.assertEqual(missing_key.status_code, 422, missing_key.text)
        missing_csrf = self.family.post(
            "/api/v1/family-invitations",
            json=body.model_dump(mode="json", by_alias=True),
            headers={"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(missing_csrf.status_code, 403, missing_csrf.text)
        for missing in ("policy_version", "policy_digest"):
            with self.subTest(missing=missing):
                response = self.family.post(
                    "/api/v1/family-invitations",
                    json=body.model_dump(mode="json", by_alias=True, exclude={missing}),
                    headers=self.owner.headers(),
                )
                self.assertEqual(response.status_code, 422, response.text)
        forged = body.model_dump(mode="json", by_alias=True)
        forged["createdBy"] = self.receiver.user_id
        response = self.family.post("/api/v1/family-invitations", json=forged, headers=self.owner.headers())
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.counts(), CreationCounts(0, 0, 0, 0, 0, 1, 0))
