from _thread import LockType
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from threading import Lock
from uuid import uuid4

from fastapi.testclient import TestClient

from shenban.api.app import create_app
from shenban.api.service import SpeechService
from shenban.product.children.models import (
    ChildProfile,
    ChildView,
    CreateChildRequest,
    PrepareConsentRequest,
    PreparedConsentView,
)
from shenban.product.children.onboarding.fixtures import issue_synthetic_permission
from shenban.product.database import connect
from shenban.product.families.members.models import FamilyMember
from shenban.product.identity import provision_identity
from shenban.product.identity.models import IdentityResponse, LoginRequest, Role
from shenban.product.responses import ApiReply
from tests.product.support import ChildFixture, NoSpeech, ProductTestCase


@dataclass
class AdvancingClock:
    now: datetime
    lock: LockType = field(default_factory=Lock, repr=False)

    def __call__(self) -> datetime:
        with self.lock:
            value = self.now
            self.now += timedelta(milliseconds=1)
            return value


@dataclass(frozen=True)
class SyntheticCoGuardian:
    client: TestClient
    user_id: str
    csrf: str
    relationship_id: str


@dataclass(frozen=True)
class ValidationSnapshot:
    verification_ref: str = field(repr=False)
    verified_at: float | None
    archived_at: float | None
    created_at: float
    created_by: str
    role: str


class RelationshipCase(ProductTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.clock = AdvancingClock(self.now)
        self.owner = self.registered_child()

    def client(self) -> TestClient:
        return TestClient(
            create_app(
                SpeechService(NoSpeech(), self.root / "audio"),
                product_settings=self.settings,
                product_clock=self.clock,
            ),
            base_url="https://testserver",
        )

    def co_guardian(self) -> SyntheticCoGuardian:
        issued = provision_identity(
            self.settings, "共同监护撤销合成夹具", (Role.GUARDIAN, Role.ADMIN), clock=self.clock
        )
        client = self.client()
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        login = client.post(
            "/api/v1/session/login", json=LoginRequest(credential=issued.credential).model_dump(by_alias=True)
        )
        self.assertEqual(login.status_code, 200)
        identity = IdentityResponse.model_validate_json(login.content)
        relationship_id = str(uuid4())
        self.seed_co(issued.user_id, self.owner.child.child_id, relationship_id)
        return SyntheticCoGuardian(client, issued.user_id, identity.meta.csrf_token, relationship_id)

    def seed_co(self, guardian_id: str, child_id: str, relationship_id: str) -> None:
        moment = self.clock().timestamp()
        with connect(self.settings) as connection:
            connection.execute(
                "INSERT INTO guardian_children "
                "(relationship_id, guardian_id, child_id, role, status, verification_ref, verified_at, revision, "
                "created_at, updated_at, created_by) VALUES (?, ?, ?, 'co_guardian', 'verified', ?, ?, 1, ?, ?, ?)",
                (
                    relationship_id,
                    guardian_id,
                    child_id,
                    f"synthetic-revocation-fixture-only-{uuid4()}",
                    moment,
                    moment,
                    moment,
                    guardian_id,
                ),
            )

    def new_child(self, client: TestClient, actor_id: str, csrf: str) -> ChildView:
        profile = ChildProfile(nickname="另一合成档案", age_years=7)
        permit = issue_synthetic_permission(self.settings, actor_id, profile, clock=self.clock)
        prepared = PrepareConsentRequest(
            operation_id=uuid4(),
            profile=profile,
            verification_ref=permit.verification_ref,
            policy_version=permit.policy_version,
            service=True,
        )
        headers = {"X-CSRF-Token": csrf, "Idempotency-Key": str(prepared.operation_id)}
        response = client.post(
            "/api/v1/onboarding/consents", json=prepared.model_dump(mode="json", by_alias=True), headers=headers
        )
        self.assertEqual(response.status_code, 201)
        consent = ApiReply[PreparedConsentView].model_validate_json(response.content).data
        created = client.post(
            "/api/v1/children",
            headers=headers,
            json=CreateChildRequest(
                nickname=profile.nickname,
                age_years=profile.age_years,
                verification_ref=permit.verification_ref,
                consent_id=consent.consent_id,
            ).model_dump(mode="json", by_alias=True),
        )
        self.assertEqual(created.status_code, 201)
        return ApiReply[ChildView].model_validate_json(created.content).data

    def revoke_path(self, relationship_id: str, child: ChildView | None = None) -> str:
        return (
            f"/api/v1/children/{(child or self.owner.child).child_id}/guardian-relationships/{relationship_id}/revoke"
        )

    def operation_path(self, key: str, fixture: ChildFixture | None = None) -> str:
        return f"/api/v1/children/{(fixture or self.owner).child.child_id}/family-relationship-operations/{key}"

    def members(self, *, history: bool = False) -> tuple[FamilyMember, ...]:
        response = self.owner.client.get(
            f"/api/v1/children/{self.owner.child.child_id}/family-members",
            params={"includeHistory": str(history).lower()},
        )
        self.assertEqual(response.status_code, 200)
        return ApiReply[tuple[FamilyMember, ...]].model_validate_json(response.content).data

    def validation(self, relationship_id: str) -> ValidationSnapshot:
        with connect(self.settings) as connection:
            row = connection.execute(
                "SELECT verification_ref, verified_at, archived_at, created_at, created_by, role "
                "FROM guardian_children WHERE relationship_id = ?",
                (relationship_id,),
            ).fetchone()
        assert row is not None
        return ValidationSnapshot(
            str(row[0]),
            float(row[1]) if row[1] is not None else None,
            float(row[2]) if row[2] is not None else None,
            float(row[3]),
            str(row[4]),
            str(row[5]),
        )

    def side_effect_counts(self) -> tuple[int, int, int, int]:
        with connect(self.settings) as connection:
            row = connection.execute(
                "SELECT (SELECT count(*) FROM product_family_relationship_operations), "
                "(SELECT count(*) FROM product_family_relationship_revocations), "
                "(SELECT count(*) FROM product_audit_events WHERE action = 'guardian_relationship.revoked'), "
                "(SELECT count(*) FROM product_outbox WHERE event_type = 'guardian_relationship.revoked')"
            ).fetchone()
        assert row is not None
        return int(row[0]), int(row[1]), int(row[2]), int(row[3])

    def closed_synthetic_client(self) -> TestClient:
        return TestClient(
            create_app(
                SpeechService(NoSpeech(), self.root / "closed-audio"),
                product_settings=replace(self.settings, allow_synthetic_data=False),
                product_clock=self.clock,
            ),
            base_url="https://testserver",
        )
