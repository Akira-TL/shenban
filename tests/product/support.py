import tempfile
import unittest
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from shenban.api.app import create_app
from shenban.api.models import ModelChoice, Recognition
from shenban.api.service import SpeechService
from shenban.product.children.models import ChildProfile, ChildView, CreateChildRequest, PrepareConsentRequest
from shenban.product.children.onboarding.fixtures import issue_synthetic_permission
from shenban.product.database import ProductSettings
from shenban.product.identity import provision_identity
from shenban.product.identity.models import Role


class NoSpeech:
    def recognize(self, path: Path, model: ModelChoice) -> Recognition:
        raise AssertionError("档案管理不得调用语音模型")


@dataclass(frozen=True)
class ChildFixture:
    client: TestClient
    actor_id: str
    csrf: str
    child: ChildView

    def headers(self, key: str | None = None) -> dict[str, str]:
        return {"X-CSRF-Token": self.csrf, "Idempotency-Key": key or str(uuid4())}


class ProductTestCase(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.settings = ProductSettings(database_path=self.root / "state.sqlite3", allow_synthetic_data=True)
        self.now = datetime(2026, 12, 1, 8, tzinfo=UTC)

    def client(self) -> TestClient:
        return TestClient(
            create_app(
                SpeechService(NoSpeech(), self.root / "audio"),
                product_settings=self.settings,
                product_clock=lambda: self.now,
            ),
            base_url="https://testserver",
        )

    def registered_child(self, *, model_improvement: bool = False) -> ChildFixture:
        issued = provision_identity(self.settings, "档案管理测试", (Role.GUARDIAN,), clock=lambda: self.now)
        profile = ChildProfile(nickname="档案小星", age_years=6)
        permit = issue_synthetic_permission(self.settings, issued.user_id, profile, clock=lambda: self.now)
        client = self.client()
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        login = client.post("/api/v1/session/login", json={"credential": issued.credential})
        self.assertEqual(login.status_code, 200)
        csrf = str(login.json()["meta"]["csrfToken"])
        prepare = PrepareConsentRequest(
            operation_id=uuid4(),
            profile=profile,
            verification_ref=permit.verification_ref,
            policy_version=permit.policy_version,
            service=True,
            model_improvement=model_improvement,
        )
        headers = {"X-CSRF-Token": csrf, "Idempotency-Key": str(prepare.operation_id)}
        prepared = client.post(
            "/api/v1/onboarding/consents", json=prepare.model_dump(mode="json", by_alias=True), headers=headers
        )
        self.assertEqual(prepared.status_code, 201)
        body = CreateChildRequest(
            nickname=profile.nickname,
            age_years=profile.age_years,
            verification_ref=permit.verification_ref,
            consent_id=prepared.json()["data"]["consentId"],
        )
        created = client.post("/api/v1/children", json=body.model_dump(mode="json", by_alias=True), headers=headers)
        self.assertEqual(created.status_code, 201)
        return ChildFixture(client, issued.user_id, csrf, ChildView.model_validate(created.json()["data"]))
