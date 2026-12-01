from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Literal
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import AwareDatetime

from shenban.api.app import create_app
from shenban.api.service import SpeechService
from shenban.product.children.models import (
    ChildProfile,
    ChildView,
    ConsentView,
    CreateChildRequest,
    PrepareConsentRequest,
    PreparedConsentView,
)
from shenban.product.children.onboarding.fixtures import issue_synthetic_permission
from shenban.product.consents.models import RevokeConsent
from shenban.product.database import connect
from shenban.product.errors import ApiModel
from shenban.product.identity import provision_identity
from shenban.product.identity.models import IdentityResponse, LoginRequest, LogoutRequest, Role
from shenban.product.identity.store import IdentityStore
from shenban.product.responses import ApiReply

from ..support import NoSpeech, ProductTestCase


class MemberContract(ApiModel):
    relationship_id: str
    child_id: str
    guardian_id: str
    display_name: str
    account_status: Literal["active", "suspended"]
    role: Literal["primary", "co_guardian"]
    relationship_status: Literal["pending", "verified", "revoked"]
    verified_at: AwareDatetime | None
    archived_at: AwareDatetime | None
    revision: int
    created_at: AwareDatetime
    updated_at: AwareDatetime
    created_by: str
    data_origin: Literal["synthetic", "real"]


@dataclass(frozen=True)
class SyntheticRelation:
    relationship_id: str
    guardian_id: str
    verification_ref: str


class FamilyMembersTests(ProductTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.owner = self.registered_child()
        self.path = f"/api/v1/children/{self.owner.child.child_id}/family-members"

    def synthetic_relation(
        self,
        number: int,
        *,
        verified_at: datetime | None,
        status: Literal["pending", "verified", "revoked"] = "verified",
        archived_at: datetime | None = None,
        account_status: Literal["active", "suspended"] = "active",
    ) -> SyntheticRelation:
        issued = provision_identity(
            self.settings, f"合成关系账号{number}", (Role.GUARDIAN,), clock=lambda: self.now - timedelta(days=3)
        )
        relationship_id = f"30000000-0000-4000-8000-{number:012d}"
        reference = f"synthetic-list-fixture-only-{uuid4()}"
        with connect(self.settings) as connection:
            connection.execute(
                "INSERT INTO guardian_children "
                "(relationship_id, guardian_id, child_id, role, status, verification_ref, verified_at, revision, "
                "created_at, updated_at, created_by, archived_at) "
                "VALUES (?, ?, ?, 'co_guardian', ?, ?, ?, 1, ?, ?, ?, ?)",
                (
                    relationship_id,
                    issued.user_id,
                    self.owner.child.child_id,
                    status,
                    reference,
                    verified_at.timestamp() if verified_at is not None else None,
                    (self.now - timedelta(days=1)).timestamp(),
                    (self.now - timedelta(seconds=5)).timestamp(),
                    issued.user_id,
                    archived_at.timestamp() if archived_at is not None else None,
                ),
            )
            if account_status != "active":
                connection.execute(
                    "UPDATE identity_users SET status = ? WHERE user_id = ?", (account_status, issued.user_id)
                )
        return SyntheticRelation(relationship_id, issued.user_id, reference)

    def members(self, *, history: bool = False) -> ApiReply[tuple[MemberContract, ...]]:
        response = self.owner.client.get(self.path, params={"includeHistory": str(history).lower()})
        self.assertEqual(response.status_code, 200)
        return ApiReply[tuple[MemberContract, ...]].model_validate_json(response.content)

    def another_owned_child(self) -> ChildView:
        profile = ChildProfile(nickname="同账号另一合成档案", age_years=6)
        proof = issue_synthetic_permission(self.settings, self.owner.actor_id, profile, clock=lambda: self.now)
        key = uuid4()
        prepared = self.owner.client.post(
            "/api/v1/onboarding/consents",
            json=PrepareConsentRequest(
                operation_id=key,
                profile=profile,
                verification_ref=proof.verification_ref,
                policy_version=proof.policy_version,
                service=True,
            ).model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(str(key)),
        )
        self.assertEqual(prepared.status_code, 201)
        consent_id = ApiReply[PreparedConsentView].model_validate_json(prepared.content).data.consent_id
        created = self.owner.client.post(
            "/api/v1/children",
            json=CreateChildRequest(
                nickname=profile.nickname,
                age_years=profile.age_years,
                verification_ref=proof.verification_ref,
                consent_id=consent_id,
            ).model_dump(mode="json", by_alias=True),
            headers=self.owner.headers(str(key)),
        )
        self.assertEqual(created.status_code, 201)
        return ApiReply[ChildView].model_validate_json(created.content).data

    def test_real_application_returns_only_actual_primary_relationship_and_saved_facts(self) -> None:
        created = self.now
        self.now += timedelta(minutes=3)
        response = self.owner.client.get(self.path)
        self.assertEqual(response.status_code, 200)
        reply = ApiReply[tuple[MemberContract, ...]].model_validate_json(response.content)
        self.assertEqual(len(reply.data), 1)
        member = reply.data[0]
        self.assertEqual((member.child_id, member.guardian_id), (self.owner.child.child_id, self.owner.actor_id))
        self.assertEqual(
            (member.role, member.relationship_status, member.account_status), ("primary", "verified", "active")
        )
        self.assertEqual(member.display_name, "档案管理测试")
        self.assertEqual((member.verified_at, member.created_at, member.updated_at), (created, created, created))
        self.assertEqual(
            (member.created_by, member.data_origin, member.revision), (self.owner.actor_id, "synthetic", 1)
        )
        self.assertIsNone(member.archived_at)
        self.assertFalse(reply.meta.has_more)
        self.assertIsNone(reply.meta.next_cursor)
        self.assertEqual(response.headers.get("cache-control"), "no-store")
        self.assertEqual(reply.meta.server_time, self.now)
        for forbidden in ("verificationRef", "verification_ref", "credential", "contact", "audio", "token"):
            self.assertTrue(forbidden not in response.text, "家庭关系响应包含非最小字段")

    def test_current_filter_and_explicit_history_report_actual_relationship_and_account_states(self) -> None:
        active = self.synthetic_relation(1, verified_at=self.now - timedelta(hours=2))
        self.synthetic_relation(2, status="pending", verified_at=None)
        self.synthetic_relation(3, status="revoked", verified_at=self.now - timedelta(hours=2))
        self.synthetic_relation(
            4, verified_at=self.now - timedelta(hours=2), archived_at=self.now - timedelta(minutes=1)
        )
        self.synthetic_relation(5, verified_at=self.now + timedelta(hours=1))
        self.synthetic_relation(6, verified_at=None)
        suspended = self.synthetic_relation(7, verified_at=self.now - timedelta(hours=2), account_status="suspended")
        current = self.members().data
        self.assertEqual(
            {item.guardian_id for item in current}, {self.owner.actor_id, active.guardian_id, suspended.guardian_id}
        )
        saved = next(item for item in current if item.guardian_id == active.guardian_id)
        self.assertEqual(
            (saved.created_by, saved.created_at, saved.updated_at),
            (
                active.guardian_id,
                self.now - timedelta(days=1),
                self.now - timedelta(seconds=5),
            ),
        )
        self.assertEqual(
            next(item.account_status for item in current if item.guardian_id == suspended.guardian_id), "suspended"
        )
        history = self.members(history=True).data
        self.assertEqual(len(history), 8)
        self.assertEqual({item.relationship_status for item in history}, {"pending", "verified", "revoked"})
        self.assertTrue(any(item.archived_at is not None for item in history))
        self.assertTrue(any(item.verified_at is not None and item.verified_at > self.now for item in history))
        payload = self.owner.client.get(self.path, params={"includeHistory": "true"}).text
        self.assertTrue(active.verification_ref not in payload, "响应泄露合成夹具验证引用")

    def test_default_twenty_and_tied_creation_times_have_stable_nonoverlapping_pages(self) -> None:
        for number in range(1, 26):
            self.synthetic_relation(number, verified_at=self.now - timedelta(hours=2))
        first = self.members()
        self.assertEqual(len(first.data), 20)
        self.assertTrue(first.meta.has_more)
        self.assertIsNotNone(first.meta.next_cursor)
        self.assertEqual(first.data[0].guardian_id, self.owner.actor_id)
        self.assertEqual(
            [item.relationship_id for item in first.data[1:]],
            [f"30000000-0000-4000-8000-{number:012d}" for number in range(25, 6, -1)],
        )
        response = self.owner.client.get(self.path, params={"cursor": first.meta.next_cursor or ""})
        self.assertEqual(response.status_code, 200)
        second = ApiReply[tuple[MemberContract, ...]].model_validate_json(response.content)
        self.assertEqual(
            [item.relationship_id for item in second.data],
            [f"30000000-0000-4000-8000-{number:012d}" for number in range(6, 0, -1)],
        )
        self.assertFalse(second.meta.has_more)
        self.assertIsNone(second.meta.next_cursor)
        all_rows = self.owner.client.get(self.path, params={"limit": 100})
        self.assertEqual(len(ApiReply[tuple[MemberContract, ...]].model_validate_json(all_rows.content).data), 26)
        for value in (0, -1, 101):
            self.assertEqual(self.owner.client.get(self.path, params={"limit": value}).status_code, 422)

    def test_cursor_is_bound_to_actor_child_and_history_and_invalid_values_are_rejected(self) -> None:
        self.synthetic_relation(1, verified_at=self.now - timedelta(hours=2))
        first = self.owner.client.get(self.path, params={"limit": 1})
        cursor = ApiReply[tuple[MemberContract, ...]].model_validate_json(first.content).meta.next_cursor
        assert cursor is not None
        self.assertEqual(
            self.owner.client.get(self.path, params={"cursor": cursor, "includeHistory": "true"}).status_code, 422
        )
        other_child = self.another_owned_child()
        other_path = f"/api/v1/children/{other_child.child_id}/family-members"
        self.assertEqual(self.owner.client.get(other_path, params={"cursor": cursor}).status_code, 422)
        other_owner = self.registered_child()
        other_path = f"/api/v1/children/{other_owner.child.child_id}/family-members"
        self.assertEqual(other_owner.client.get(other_path, params={"cursor": cursor}).status_code, 422)
        self.assertEqual(other_owner.client.get(self.path, params={"cursor": cursor}).status_code, 404)
        for value in ("", "not-a-cursor", "a" * 2049):
            self.assertEqual(self.owner.client.get(self.path, params={"cursor": value}).status_code, 422)
        duplicate = self.owner.client.get(self.path, params=[("includeHistory", "true"), ("includeHistory", "false")])
        self.assertEqual(duplicate.status_code, 422)

    def test_verified_co_guardian_creator_and_global_administrator_are_not_primary(self) -> None:
        co = self.synthetic_relation(1, verified_at=self.now - timedelta(hours=2))
        issued = IdentityStore(self.settings).issue(co.guardian_id, self.now)
        with self.client() as co_client:
            login = co_client.post(
                "/api/v1/session/login", json=LoginRequest(credential=issued.credential).model_dump(by_alias=True)
            )
            self.assertEqual(login.status_code, 200)
            self.assertEqual(co_client.get(f"/api/v1/children/{self.owner.child.child_id}").status_code, 200)
            self.assertEqual(co_client.get(self.path).status_code, 404)
            self.assertEqual(co_client.get(self.path, params={"includeHistory": "true"}).status_code, 404)
        admin = provision_identity(self.settings, "仅全局管理员标签", (Role.ADMIN,), clock=lambda: self.now)
        with self.client() as admin_client:
            admin_client.post(
                "/api/v1/session/login", json=LoginRequest(credential=admin.credential).model_dump(by_alias=True)
            )
            self.assertEqual(admin_client.get(self.path).status_code, 403)
        with self.client() as anonymous:
            self.assertEqual(anonymous.get(self.path).status_code, 401)
        self.assertEqual(len(self.members().data), 2)

    def test_each_page_rechecks_primary_after_controlled_relationship_loss(self) -> None:
        self.synthetic_relation(1, verified_at=self.now - timedelta(hours=2))
        first = self.owner.client.get(self.path, params={"limit": 1})
        cursor = ApiReply[tuple[MemberContract, ...]].model_validate_json(first.content).meta.next_cursor
        assert cursor is not None
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE guardian_children SET status = 'revoked', revision = revision + 1 "
                "WHERE child_id = ? AND guardian_id = ?",
                (self.owner.child.child_id, self.owner.actor_id),
            )
        self.assertEqual(self.owner.client.get("/api/v1/me").status_code, 200)
        self.assertEqual(self.owner.client.get(self.path, params={"cursor": cursor}).status_code, 404)
        self.assertEqual(self.owner.client.get(self.path, params={"includeHistory": "true"}).status_code, 404)

    def test_revoked_session_and_closed_synthetic_mode_cannot_read(self) -> None:
        self.assertEqual(self.owner.client.get(self.path).status_code, 200)
        app = create_app(
            SpeechService(NoSpeech(), self.root / "audio"),
            product_settings=replace(self.settings, allow_synthetic_data=False),
            product_clock=lambda: self.now,
        )
        with TestClient(app, base_url="https://testserver") as closed:
            closed.cookies.update(self.owner.client.cookies)
            self.assertEqual(closed.get(self.path).status_code, 404)
        me = IdentityResponse.model_validate_json(self.owner.client.get("/api/v1/me").content)
        token = self.owner.client.cookies.get(self.settings.cookie_name)
        assert token is not None
        logout = self.owner.client.post(
            "/api/v1/session/logout",
            json=LogoutRequest(session_id=me.meta.session_id).model_dump(by_alias=True),
            headers={"X-CSRF-Token": self.owner.csrf},
        )
        self.assertEqual(logout.status_code, 204)
        with self.client() as old:
            old.cookies.set(self.settings.cookie_name, token)
            self.assertEqual(old.get(self.path).status_code, 401)

    def test_service_consent_withdrawal_does_not_block_actual_primary_relationship_management(self) -> None:
        response = self.owner.client.get(f"/api/v1/children/{self.owner.child.child_id}/consents")
        service = next(
            item
            for item in ApiReply[tuple[ConsentView, ...]].model_validate_json(response.content).data
            if item.purpose == "service"
        )
        revoked = self.owner.client.post(
            f"/api/v1/consents/{service.consent_id}/revoke",
            json=RevokeConsent(
                reason="合成资料必要服务撤回后仍管理家庭关系",
                expected_revision=service.revision,
            ).model_dump(by_alias=True),
            headers=self.owner.headers(),
        )
        self.assertEqual(revoked.status_code, 200)
        self.assertEqual(self.owner.client.get(self.path).status_code, 200)
        self.assertEqual(self.owner.client.get(self.path, params={"includeHistory": "true"}).status_code, 200)
