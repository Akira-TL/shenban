import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from typing import Literal
from uuid import uuid4

from shenban.product.children.models import ConsentView
from shenban.product.consents.models import RevokeConsent
from shenban.product.database import connect
from shenban.product.errors import ApiModel, ErrorResponse
from shenban.product.families.invitations.resources import FamilyInvitationView
from shenban.product.identity import provision_identity
from shenban.product.identity.models import IdentityResponse, LoginRequest, Role
from shenban.product.responses import ApiReply

from .invitation_revocation_support import RevocationCase


class RevocationBody(ApiModel):
    reason: str
    expected_revision: int


class OperationContract(ApiModel):
    operation_id: str
    child_id: str
    status: Literal["completed"]
    result: FamilyInvitationView


class InvalidBody(ApiModel):
    reason: str | int
    expected_revision: int | bool


class FamilyInvitationRevocationTests(RevocationCase):
    def test_revoke_returns_actual_terminal_view_and_original_operation_is_readable(self) -> None:
        created = self.create_invitation(self.body()).data
        key = str(uuid4())
        self.now += timedelta(seconds=1)
        response = self.family.post(
            self.path(f"family-invitations/{created.invitation_id}/revoke"),
            json=RevocationBody(reason="本次合成家庭邀请不再使用", expected_revision=1).model_dump(by_alias=True),
            headers=self.owner.headers(key),
        )
        self.assertEqual(response.status_code, 200)
        reply = ApiReply[FamilyInvitationView].model_validate_json(response.content)
        self.assertEqual(
            (reply.data.status, reply.data.effective_status, reply.data.revision), ("revoked", "revoked", 2)
        )
        self.assertEqual(reply.data.updated_at, self.now)
        self.assertEqual(
            (reply.data.created_at, reply.data.created_by, reply.data.policy_digest),
            (created.created_at, created.created_by, created.policy_digest),
        )
        self.assertIsNone(reply.data.accepted_by)
        self.assertIsNone(reply.data.relationship_id)
        self.assertEqual((reply.meta.operation_id, reply.meta.revision), (key, 2))
        self.assertEqual(response.headers.get("cache-control"), "no-store")
        self.assertGreaterEqual(reply.meta.server_time, reply.data.updated_at)
        restored = self.family.get(self.path(f"family-invitation-revocation-operations/{key}"))
        self.assertEqual(restored.status_code, 200)
        original = ApiReply[OperationContract].model_validate_json(restored.content)
        self.assertEqual(original.data.result, reply.data)
        self.assertEqual(original.data.operation_id, key)
        self.assert_public(response.text)
        self.assertTrue("reason" not in response.text)

    def test_retry_and_original_get_keep_the_same_fact_after_deadline_without_new_events(self) -> None:
        body = self.body()
        creation_key, key = str(uuid4()), str(uuid4())
        created = self.create_invitation(body, creation_key).data
        before_counts = self.counts()
        response = self.revoke(created.invitation_id, key=key)
        self.assertEqual(response.status_code, 200)
        original = ApiReply[FamilyInvitationView].model_validate_json(response.content).data
        self.now = created.expires_at + timedelta(seconds=1)
        repeated = self.revoke(created.invitation_id, key=key)
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual(ApiReply[FamilyInvitationView].model_validate_json(repeated.content).data, original)
        restored = self.family.get(self.path(f"family-invitation-revocation-operations/{key}"))
        self.assertEqual(restored.status_code, 200)
        self.assertEqual(ApiReply[OperationContract].model_validate_json(restored.content).data.result, original)
        self.assertEqual(
            (self.revocation_counts().receipts, self.revocation_counts().audit, self.revocation_counts().outbox),
            (1, 1, 1),
        )
        after_counts = self.counts()
        self.assertEqual(
            (after_counts.relationships, after_counts.grants), (before_counts.relationships, before_counts.grants)
        )
        self.assertEqual(self.revoke(created.invitation_id, revision=2).status_code, 409)
        self.assertEqual(self.invitation(created.invitation_id).status, "revoked")

    def test_old_creation_replay_cannot_reissue_the_revoked_invitation_token(self) -> None:
        body, creation_key = self.body(), str(uuid4())
        created = self.create_invitation(body, creation_key).data
        self.assertIsNotNone(created.acceptance_path)
        self.assertEqual(self.revoke(created.invitation_id).status_code, 200)
        replayed = self.create_invitation(body, creation_key).data
        self.assertIsNone(replayed.acceptance_path)
        self.assertEqual(self.invitation(created.invitation_id).effective_status, "revoked")

    def test_new_keys_reject_expiry_and_conflict_without_modifying_other_invitation(self) -> None:
        first = self.create_invitation(self.body()).data
        another = provision_identity(self.settings, "另一合成收件人", (Role.GUARDIAN,), clock=self.clock)
        second = self.create_invitation(self.body(receiver_id=another.user_id)).data
        conflict = self.revoke(first.invitation_id, revision=2)
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(ErrorResponse.model_validate_json(conflict.content).error.code, "REVISION_CONFLICT")
        self.assertEqual(self.invitation(first.invitation_id).status, "invited")
        self.assertEqual(self.revoke(first.invitation_id).status_code, 200)
        self.assertEqual(self.invitation(second.invitation_id).status, "invited")
        self.now = second.expires_at
        self.assertEqual(self.revoke(second.invitation_id).status_code, 410)
        self.assertEqual(self.invitation(second.invitation_id).status, "expired")
        self.assertEqual(self.revocation_counts().receipts, 1)

    def test_same_key_changed_reason_revision_invitation_or_child_is_a_mismatch(self) -> None:
        created = self.create_invitation(self.body()).data
        key = str(uuid4())
        self.assertEqual(self.revoke(created.invitation_id, key=key).status_code, 200)
        for response in (
            self.revoke(created.invitation_id, key=key, reason="更换后的另一原因"),
            self.revoke(created.invitation_id, key=key, revision=2),
            self.revoke(str(uuid4()), key=key),
        ):
            self.assertEqual(response.status_code, 409)
            self.assertEqual(ErrorResponse.model_validate_json(response.content).error.code, "IDEMPOTENCY_MISMATCH")
        other_child = self.another_child()
        changed_child = self.revoke(created.invitation_id, key=key, child_id=other_child.child_id)
        self.assertEqual(changed_child.status_code, 409)
        self.assertEqual(self.revocation_counts().receipts, 1)
        wrong_get = self.family.get(
            f"/api/v1/children/{other_child.child_id}/family-invitation-revocation-operations/{key}"
        )
        self.assertEqual(wrong_get.status_code, 404)

    def test_service_withdrawn_and_gateway_or_signing_key_unavailable_still_allow_primary_revoke(self) -> None:
        created = self.create_invitation(self.body()).data
        response = self.family.get(self.path("consents"))
        service = next(
            item
            for item in ApiReply[tuple[ConsentView, ...]].model_validate_json(response.content).data
            if item.purpose == "service"
        )
        revoked = self.family.post(
            f"/api/v1/consents/{service.consent_id}/revoke",
            json=RevokeConsent(
                reason="仅撤回必要服务用途",
                expected_revision=service.revision,
            ).model_dump(by_alias=True),
            headers=self.owner.headers(),
        )
        self.assertEqual(revoked.status_code, 200)
        calls = len(self.network.calls)
        self.network.context_status = 503
        self.settings = replace(self.settings, invitation_signing_key=None)
        with self.client() as current:
            current.cookies.update(self.family.cookies)
            key = str(uuid4())
            self.assertEqual(self.revoke(created.invitation_id, key=key, client=current).status_code, 200)
            self.assertEqual(current.get(self.path(f"family-invitation-revocation-operations/{key}")).status_code, 200)
        self.assertEqual(len(self.network.calls), calls)

    def test_concurrent_same_key_has_one_terminal_version_receipt_audit_and_outbox(self) -> None:
        created = self.create_invitation(self.body()).data
        key = str(uuid4())

        def cancel(_: int) -> tuple[int, FamilyInvitationView]:
            response = self.revoke(created.invitation_id, key=key)
            return response.status_code, ApiReply[FamilyInvitationView].model_validate_json(response.content).data

        with ThreadPoolExecutor(max_workers=4) as pool:
            replies = tuple(pool.map(cancel, range(4)))
        self.assertEqual([status for status, _ in replies], [200, 200, 200, 200])
        self.assertTrue(all(view == replies[0][1] for _, view in replies))
        self.assertEqual(replies[0][1].revision, 2)
        counts = self.revocation_counts()
        self.assertEqual((counts.receipts, counts.audit, counts.outbox), (1, 1, 1))

    def test_audit_and_outbox_failure_roll_back_the_invitation_and_receipt(self) -> None:
        created = self.create_invitation(self.body()).data
        key = str(uuid4())
        with connect(self.settings) as connection:
            connection.executescript(
                "CREATE TRIGGER controlled_family_revoke_failure BEFORE INSERT ON product_outbox "
                "WHEN NEW.event_type = 'family_invitation.revoked' "
                "BEGIN SELECT RAISE(ABORT, 'controlled family revocation outbox failure'); END;"
            )
        response = self.revoke(created.invitation_id, key=key)
        self.assertEqual(response.status_code, 503)
        unchanged = self.invitation(created.invitation_id)
        self.assertEqual((unchanged.status, unchanged.revision), ("invited", 1))
        counts = self.revocation_counts()
        self.assertEqual((counts.receipts, counts.audit, counts.outbox), (0, 0, 0))
        self.assertEqual(self.family.get(self.path(f"family-invitation-revocation-operations/{key}")).status_code, 404)
        with connect(self.settings) as connection:
            connection.execute("DROP TRIGGER controlled_family_revoke_failure")
        self.assertEqual(self.revoke(created.invitation_id, key=key).status_code, 200)

    def test_original_fact_is_immutable_and_private_reason_does_not_enter_general_events(self) -> None:
        created = self.create_invitation(self.body()).data
        reason, key = "私有撤回原因不进入通用事件", str(uuid4())
        self.assertEqual(self.revoke(created.invitation_id, key=key, reason=reason).status_code, 200)
        with connect(self.settings) as connection:
            row = connection.execute(
                "SELECT reason, before_json, after_json, request_id FROM product_family_invitation_revocations "
                "WHERE actor_id = ? AND operation_id = ?",
                (self.owner.actor_id, key),
            ).fetchone()
            assert row is not None
            before = FamilyInvitationView.model_validate_json(row[1])
            after = FamilyInvitationView.model_validate_json(row[2])
            self.assertEqual((row[0], before.status, after.status), (reason, "invited", "revoked"))
            self.assertEqual((before.revision, after.revision), (1, 2))
            self.assertEqual(
                (before.policy_digest, after.policy_digest), (created.policy_digest, created.policy_digest)
            )
            event = connection.execute(
                "SELECT actor_id, child_id, diff, request_id FROM product_audit_events "
                "WHERE action = 'family_invitation.revoked' AND resource_id = ?",
                (created.invitation_id,),
            ).fetchone()
            self.assertEqual((event[0], event[1], event[3]), (self.owner.actor_id, created.child_id, row[3]))
            self.assertTrue(reason not in event[2])
            payload = str(
                connection.execute(
                    "SELECT payload_json FROM product_outbox WHERE event_type = 'family_invitation.revoked' "
                    "AND resource_id = ?",
                    (created.invitation_id,),
                ).fetchone()[0]
            )
            self.assertTrue(reason not in payload)
        for statement in (
            "UPDATE product_family_invitation_revocations SET reason = 'changed'",
            "DELETE FROM product_family_invitation_revocations",
        ):
            with self.assertRaises(sqlite3.IntegrityError), connect(self.settings) as connection:
                connection.execute(statement)
        self.assertEqual(self.family.get(self.path(f"family-invitation-revocation-operations/{key}")).status_code, 200)

    def test_foreign_actor_and_lost_primary_cannot_revoke_or_restore_even_as_original_creator(self) -> None:
        created = self.create_invitation(self.body()).data
        key = str(uuid4())
        login_body = LoginRequest(credential=self.receiver.credential)
        with self.client() as foreign:
            login = foreign.post("/api/v1/session/login", json=login_body.model_dump(by_alias=True))
            self.assertEqual(login.status_code, 200)
            csrf = IdentityResponse.model_validate_json(login.content).meta.csrf_token
            self.assertEqual(self.revoke(created.invitation_id, client=foreign, csrf=csrf).status_code, 404)
        self.assertEqual(self.revoke(created.invitation_id, key=key).status_code, 200)
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE guardian_children SET status = 'revoked', revision = revision + 1 "
                "WHERE guardian_id = ? AND child_id = ?",
                (self.owner.actor_id, self.owner.child.child_id),
            )
        self.assertEqual(self.family.get("/api/v1/me").status_code, 200)
        self.assertEqual(self.revoke(created.invitation_id, key=key).status_code, 404)
        self.assertEqual(self.family.get(self.path(f"family-invitation-revocation-operations/{key}")).status_code, 404)

    def test_uuid_csrf_reason_and_strict_revision_rejection_do_not_change_invitation(self) -> None:
        created = self.create_invitation(self.body()).data
        path = self.path(f"family-invitations/{created.invitation_id}/revoke")
        for body in (
            InvalidBody(reason="", expected_revision=1),
            InvalidBody(reason="   ", expected_revision=1),
            InvalidBody(reason=1, expected_revision=1),
            InvalidBody(reason="原因", expected_revision=True),
            InvalidBody(reason="原因", expected_revision=0),
            InvalidBody(reason="长" * 2001, expected_revision=1),
        ):
            response = self.family.post(path, json=body.model_dump(by_alias=True), headers=self.owner.headers())
            self.assertEqual(response.status_code, 422)
            self.assertEqual(response.headers.get("cache-control"), "no-store")
        payload = RevocationBody(reason="明确撤回原因", expected_revision=1).model_dump(by_alias=True)
        self.assertEqual(
            self.family.post(path, json=payload, headers=self.owner.headers("not-a-uuid")).status_code, 422
        )
        missing = self.family.post(path, json=payload, headers={"X-CSRF-Token": self.owner.csrf})
        self.assertEqual(missing.status_code, 422)
        invalid_csrf = self.family.post(
            path, json=payload, headers={"Idempotency-Key": str(uuid4()), "X-CSRF-Token": "wrong"}
        )
        self.assertEqual(invalid_csrf.status_code, 403)
        self.assertEqual(self.invitation(created.invitation_id).status, "invited")
        self.assertEqual(self.revocation_counts().receipts, 0)
