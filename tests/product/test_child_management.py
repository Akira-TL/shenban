import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
from PIL import Image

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


class ChildManagementTests(unittest.TestCase):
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

    def registered_child(self) -> ChildFixture:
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

    def test_profile_edit_checks_revision_and_preserves_other_fields(self) -> None:
        fixture = self.registered_child()
        response = fixture.client.patch(
            f"/api/v1/children/{fixture.child.child_id}",
            json={"nickname": "  新昵称  ", "expectedRevision": 1},
            headers=fixture.headers(),
        )
        self.assertEqual(response.status_code, 200)
        result = response.json()["data"]
        self.assertEqual(result["nickname"], "新昵称")
        self.assertEqual(result["revision"], 2)
        self.assertEqual(result["ageYears"], 6)
        self.assertEqual(result["ownerFamilyId"], fixture.child.owner_family_id)
        stale = fixture.client.patch(
            f"/api/v1/children/{fixture.child.child_id}",
            json={"nickname": "旧草稿", "expectedRevision": 1},
            headers=fixture.headers(),
        )
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.json()["error"]["currentRevision"], 2)
        self.assertEqual(
            fixture.client.get(f"/api/v1/children/{fixture.child.child_id}").json()["data"]["nickname"], "新昵称"
        )

    def test_birth_date_edit_replaces_age_basis_and_can_return_to_age_only(self) -> None:
        fixture = self.registered_child()
        response = fixture.client.patch(
            f"/api/v1/children/{fixture.child.child_id}",
            json={"birthDate": "2019-06-01", "expectedRevision": 1},
            headers=fixture.headers(),
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["birthDate"], "2019-06-01")
        self.assertEqual(response.json()["data"]["ageYears"], 7)
        cleared = fixture.client.patch(
            f"/api/v1/children/{fixture.child.child_id}",
            json={"birthDate": None, "expectedRevision": 2},
            headers=fixture.headers(),
        )
        self.assertEqual(cleared.status_code, 200)
        self.assertIsNone(cleared.json()["data"]["birthDate"])
        self.assertEqual(cleared.json()["data"]["ageYears"], 7)

    def test_edit_retry_and_operation_query_return_the_same_committed_revision(self) -> None:
        fixture = self.registered_child()
        key = str(uuid4())
        body = {"nickname": "重试档案", "expectedRevision": 1}
        first = fixture.client.patch(
            f"/api/v1/children/{fixture.child.child_id}", json=body, headers=fixture.headers(key)
        )
        self.assertEqual(first.status_code, 200)
        again = fixture.client.patch(
            f"/api/v1/children/{fixture.child.child_id}", json=body, headers=fixture.headers(key)
        )
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.json()["data"]["revision"], 2)
        self.assertEqual(again.json()["meta"]["operationId"], key)
        operation = fixture.client.get(f"/api/v1/child-operations/{key}")
        self.assertEqual(operation.status_code, 200)
        self.assertEqual(operation.json()["data"]["status"], "completed")
        self.assertEqual(operation.json()["data"]["result"]["nickname"], "重试档案")
        changed = fixture.client.patch(
            f"/api/v1/children/{fixture.child.child_id}",
            json={"nickname": "改变重试", "expectedRevision": 1},
            headers=fixture.headers(key),
        )
        self.assertEqual(changed.status_code, 409)

    def test_foreign_actor_and_unknown_fields_cannot_change_a_child(self) -> None:
        fixture = self.registered_child()
        bad = fixture.client.patch(
            f"/api/v1/children/{fixture.child.child_id}",
            json={"ownerFamilyId": str(uuid4()), "expectedRevision": 1},
            headers=fixture.headers(),
        )
        self.assertEqual(bad.status_code, 422)
        other = provision_identity(self.settings, "另一档案账号", (Role.GUARDIAN,), clock=lambda: self.now)
        with self.client() as client:
            login = client.post("/api/v1/session/login", json={"credential": other.credential})
            self.assertEqual(login.status_code, 200)
            response = client.patch(
                f"/api/v1/children/{fixture.child.child_id}",
                json={"nickname": "越权修改", "expectedRevision": 1},
                headers={"X-CSRF-Token": login.json()["meta"]["csrfToken"], "Idempotency-Key": str(uuid4())},
            )
            self.assertEqual(response.status_code, 404)
        current = fixture.client.get(f"/api/v1/children/{fixture.child.child_id}").json()["data"]
        self.assertEqual(current["nickname"], fixture.child.nickname)
        self.assertEqual(current["revision"], 1)

    def test_concurrent_edits_commit_only_one_expected_version(self) -> None:
        fixture = self.registered_child()

        def edit(index: int) -> int:
            response = fixture.client.patch(
                f"/api/v1/children/{fixture.child.child_id}",
                json={"nickname": f"并发档案{index}", "expectedRevision": 1},
                headers=fixture.headers(),
            )
            return int(response.status_code)

        with ThreadPoolExecutor(max_workers=4) as executor:
            statuses = list(executor.map(edit, range(4)))
        self.assertEqual(sorted(statuses), [200, 409, 409, 409])
        self.assertEqual(fixture.client.get(f"/api/v1/children/{fixture.child.child_id}").json()["data"]["revision"], 2)

    def test_invalid_profile_fields_do_not_increment_revision(self) -> None:
        fixture = self.registered_child()
        for field, value in (
            ("nickname", None),
            ("nickname", " "),
            ("nickname", "长" * 13),
            ("ageYears", "6"),
            ("ageYears", 0),
            ("gender", None),
        ):
            with self.subTest(field=field, value=value):
                response = fixture.client.patch(
                    f"/api/v1/children/{fixture.child.child_id}",
                    json={field: value, "expectedRevision": 1},
                    headers=fixture.headers(),
                )
                self.assertEqual(response.status_code, 422)
                self.assertIn(field, {error["field"] for error in response.json()["error"]["fieldErrors"]})
        self.assertEqual(fixture.client.get(f"/api/v1/children/{fixture.child.child_id}").json()["data"]["revision"], 1)

    def test_archiving_last_relation_returns_empty_list_without_deleting_child(self) -> None:
        fixture = self.registered_child()
        key = str(uuid4())
        response = fixture.client.post(
            f"/api/v1/children/{fixture.child.child_id}/archive",
            json={"reason": "暂时归档", "expectedRevision": 1},
            headers=fixture.headers(key),
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["status"], "archived")
        self.assertEqual(response.json()["data"]["childId"], fixture.child.child_id)
        self.assertEqual(fixture.client.get("/api/v1/children").json()["data"], [])
        self.assertEqual(fixture.client.get("/api/v1/me").json()["data"]["guardianChildIds"], [])
        self.assertEqual(fixture.client.get(f"/api/v1/children/{fixture.child.child_id}").status_code, 404)
        again = fixture.client.post(
            f"/api/v1/children/{fixture.child.child_id}/archive",
            json={"reason": "暂时归档", "expectedRevision": 1},
            headers=fixture.headers(key),
        )
        self.assertEqual(again.status_code, 200)
        operation = fixture.client.get(f"/api/v1/child-operations/{key}")
        self.assertEqual(operation.status_code, 200)
        self.assertEqual(operation.json()["data"]["result"]["nickname"], fixture.child.nickname)

    def test_archive_blocks_private_avatar_and_prior_update_receipts(self) -> None:
        fixture = self.registered_child()
        output = BytesIO()
        Image.new("RGBA", (32, 32), (30, 100, 200, 128)).save(output, format="PNG")
        upload = fixture.client.post(
            "/api/v1/assets/avatar",
            data={"childId": fixture.child.child_id},
            files={"file": ("avatar.png", output.getvalue(), "image/png")},
            headers=fixture.headers(),
        )
        self.assertEqual(upload.status_code, 201)
        asset_id = upload.json()["data"]["assetId"]
        edit_key = str(uuid4())
        edited = fixture.client.patch(
            f"/api/v1/children/{fixture.child.child_id}",
            json={"avatarAssetId": asset_id, "expectedRevision": 1},
            headers=fixture.headers(edit_key),
        )
        self.assertEqual(edited.status_code, 200)
        self.assertEqual(fixture.client.get(f"/api/v1/assets/avatar/{asset_id}").status_code, 200)
        archived = fixture.client.post(
            f"/api/v1/children/{fixture.child.child_id}/archive",
            json={"reason": "收起关联", "expectedRevision": 2},
            headers=fixture.headers(),
        )
        self.assertEqual(archived.status_code, 200)
        self.assertEqual(fixture.client.get(f"/api/v1/assets/avatar/{asset_id}").status_code, 404)
        self.assertEqual(fixture.client.get(f"/api/v1/child-operations/{edit_key}").status_code, 404)

    def test_archive_invalid_reason_or_stale_version_keeps_relation_active(self) -> None:
        fixture = self.registered_child()
        for reason, revision, expected in ((" ", 1, 422), ("保留关系", 2, 409)):
            response = fixture.client.post(
                f"/api/v1/children/{fixture.child.child_id}/archive",
                json={"reason": reason, "expectedRevision": revision},
                headers=fixture.headers(),
            )
            self.assertEqual(response.status_code, expected)
        self.assertEqual(len(fixture.client.get("/api/v1/children").json()["data"]), 1)

    def test_search_matches_authorized_child_identifier_and_clears_unmatched_results(self) -> None:
        fixture = self.registered_child()
        found = fixture.client.get("/api/v1/children", params={"q": fixture.child.child_id[:12].upper()})
        self.assertEqual(found.status_code, 200)
        self.assertEqual([child["childId"] for child in found.json()["data"]], [fixture.child.child_id])
        empty = fixture.client.get("/api/v1/children", params={"q": "不存在的孩子"})
        self.assertEqual(empty.json()["data"], [])
