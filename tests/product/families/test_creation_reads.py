from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

from fastapi.testclient import TestClient

from shenban.api.app import create_app
from shenban.api.service import SpeechService
from shenban.product.database import connect
from shenban.product.families.invitations.resources import (
    FamilyInvitationContextView,
    FamilyInvitationOperation,
    FamilyInvitationView,
)
from shenban.product.identity import provision_identity
from shenban.product.identity.models import LoginRequest, Role
from shenban.product.responses import ApiReply
from tests.product.support import NoSpeech

from .creation_support import FamilyCreationCase


class FamilyInvitationReadTests(FamilyCreationCase):
    def test_context_is_redacted_and_only_service_unavailability_is_mapped(self) -> None:
        response = self.family.get(self.path("family-invitation-context"))
        self.assertEqual(response.status_code, 200, response.text)
        context = ApiReply[FamilyInvitationContextView].model_validate_json(response.content)
        self.assertTrue(context.data.available)
        self.assertEqual(context.data.family_id, self.owner.child.owner_family_id)
        self.assertEqual(context.data.guardian_id, self.owner.actor_id)
        self.assertEqual(tuple(rule.role for rule in context.data.rules), ("co_guardian",))
        self.assert_public(response.text)
        self.network.context_status = 503
        unavailable = self.family.get(self.path("family-invitation-context"))
        self.assertEqual(unavailable.status_code, 200, unavailable.text)
        disabled = ApiReply[FamilyInvitationContextView].model_validate_json(unavailable.content)
        self.assertFalse(disabled.data.available)
        self.assertTrue(disabled.data.reason)
        self.assertEqual(disabled.data.rules, ())
        with self.client() as anonymous:
            self.assertEqual(anonymous.get(self.path("family-invitation-context")).status_code, 401)
        for role, expected in ((Role.TEACHER, 403), (Role.GUARDIAN, 404)):
            with self.subTest(role=role):
                issued = provision_identity(self.settings, "受控无权读取人", (role,), clock=self.clock)
                with self.client() as client:
                    login = client.post(
                        "/api/v1/session/login",
                        json=LoginRequest(credential=issued.credential).model_dump(mode="json", by_alias=True),
                    )
                    self.assertEqual(login.status_code, 200, login.text)
                    denied = client.get(self.path("family-invitation-context"))
                    self.assertEqual(denied.status_code, expected, denied.text)

    def test_missing_configuration_is_explicit_and_does_not_create_an_invitation(self) -> None:
        app = create_app(
            SpeechService(NoSpeech(), self.root / "audio"),
            product_settings=replace(self.settings, guardian_gateway_url=None),
            product_clock=self.clock,
        )
        with TestClient(app, base_url="https://testserver") as client:
            client.cookies.update(self.family.cookies)
            response = client.get(self.path("family-invitation-context"))
            self.assertEqual(response.status_code, 200, response.text)
            context = ApiReply[FamilyInvitationContextView].model_validate_json(response.content)
            self.assertFalse(context.data.available)
            self.assertIsNotNone(context.data.reason)
            rejected = client.post(
                "/api/v1/family-invitations",
                json=self.body().model_dump(mode="json", by_alias=True),
                headers=self.owner.headers(),
            )
            self.assertEqual(rejected.status_code, 503, rejected.text)
        self.assertEqual(self.counts().invitations, 0)
        self.assertEqual(self.counts().operations, 0)

    def test_pages_have_stable_order_and_actor_child_filter_bound_cursors(self) -> None:
        identifiers: set[str] = set()
        for index in range(3):
            receiver = provision_identity(self.settings, f"受控分页收件人{index}", (Role.GUARDIAN,), clock=self.clock)
            identifiers.add(
                self.create_invitation(
                    self.body(name=f"筛选组{index}", receiver_id=receiver.user_id)
                ).data.invitation_id
            )
        first_response = self.family.get(self.path("family-invitations"), params={"limit": 1})
        self.assertEqual(first_response.status_code, 200, first_response.text)
        first = ApiReply[tuple[FamilyInvitationView, ...]].model_validate_json(first_response.content)
        self.assertEqual(len(first.data), 1)
        self.assertTrue(first.meta.has_more)
        self.assertIsNotNone(first.meta.next_cursor)
        cursor = first.meta.next_cursor
        collected = list(first.data)
        while cursor:
            following = self.family.get(self.path("family-invitations"), params={"limit": 1, "cursor": cursor})
            self.assertEqual(following.status_code, 200, following.text)
            page = ApiReply[tuple[FamilyInvitationView, ...]].model_validate_json(following.content)
            self.assert_public(following.text)
            collected.extend(page.data)
            cursor = page.meta.next_cursor
        self.assertEqual({view.invitation_id for view in collected}, identifiers)
        self.assertEqual(len(collected), 3)
        self.assertEqual([view.invitation_id for view in collected], sorted(identifiers, reverse=True))
        for parameters in (
            {"cursor": first.meta.next_cursor, "q": "筛选组1"},
            {"cursor": first.meta.next_cursor, "role": "co_guardian"},
            {"cursor": first.meta.next_cursor, "status": "invited"},
            {"cursor": (first.meta.next_cursor or "") + "雪"},
            {"limit": 101},
        ):
            with self.subTest(parameters=parameters):
                self.assertEqual(self.family.get(self.path("family-invitations"), params=parameters).status_code, 422)
        another = self.another_child()
        other = self.family.get(
            f"/api/v1/children/{another.child_id}/family-invitations", params={"cursor": first.meta.next_cursor}
        )
        self.assertEqual(other.status_code, 422, other.text)
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE guardian_children SET revision = revision + 1 WHERE child_id = ?", (self.owner.child.child_id,)
            )
        stale = self.family.get(self.path("family-invitations"), params={"cursor": first.meta.next_cursor})
        self.assertEqual(stale.status_code, 422, stale.text)
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE guardian_children SET status = 'revoked' WHERE child_id = ?", (self.owner.child.child_id,)
            )
        forbidden = self.family.get(self.path("family-invitations"), params={"cursor": first.meta.next_cursor})
        self.assertEqual(forbidden.status_code, 404, forbidden.text)

    def test_original_receipt_and_expired_current_state_remain_separate(self) -> None:
        key, body = str(uuid4()), self.body()
        first = self.create_invitation(body, key)
        before = self.counts()
        self.now += timedelta(hours=2)
        response = self.family.get(self.path(f"family-invitations/{first.data.invitation_id}"))
        self.assertEqual(response.status_code, 200, response.text)
        current = ApiReply[FamilyInvitationView].model_validate_json(response.content)
        self.assertEqual(current.data.status, "expired")
        receipt_response = self.family.get(self.path(f"family-invitation-operations/{first.meta.operation_id}"))
        self.assertEqual(receipt_response.status_code, 200, receipt_response.text)
        receipt = ApiReply[FamilyInvitationOperation].model_validate_json(receipt_response.content)
        self.assertEqual(receipt.data.result.status, "invited")
        replay = self.create_invitation(body, key)
        self.assertEqual(replay.data.status, "invited")
        self.assertIsNone(replay.data.acceptance_path)
        self.assertEqual(self.counts(), before)
        replacement = self.create_invitation(self.body())
        self.assertNotEqual(replacement.data.invitation_id, first.data.invitation_id)
        self.assertEqual(self.counts().invitations, 2)
        self.assertEqual(self.counts().audit, 3)
        self.assertEqual(self.counts().outbox, 3)

    def test_single_and_operation_reads_do_not_cross_child_or_other_identity(self) -> None:
        created = self.create_invitation(self.body())
        another = self.another_child()
        for suffix in (
            f"family-invitations/{created.data.invitation_id}",
            f"family-invitation-operations/{created.meta.operation_id}",
        ):
            with self.subTest(suffix=suffix):
                response = self.family.get(f"/api/v1/children/{another.child_id}/{suffix}")
                self.assertEqual(response.status_code, 404, response.text)
        issued = provision_identity(self.settings, "受控跨账号读取", (Role.GUARDIAN,), clock=self.clock)
        with self.client() as other:
            login = other.post(
                "/api/v1/session/login",
                json=LoginRequest(credential=issued.credential).model_dump(mode="json", by_alias=True),
            )
            self.assertEqual(login.status_code, 200)
            self.assertEqual(other.get(self.path(f"family-invitations/{created.data.invitation_id}")).status_code, 404)
