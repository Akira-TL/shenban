import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from shenban.api.app import create_app
from shenban.api.models import ModelChoice, Recognition
from shenban.api.service import SpeechService
from shenban.product.children.models import ChildProfile, CreateChildRequest, PrepareConsentRequest
from shenban.product.children.onboarding.fixtures import issue_synthetic_permission
from shenban.product.database import ProductSettings
from shenban.product.identity import issue_credential, provision_identity
from shenban.product.identity.models import Role


class NoSpeech:
    def recognize(self, path: Path, model: ModelChoice) -> Recognition:
        raise AssertionError("儿童档案请求不得调用语音模型")


@dataclass(frozen=True)
class RegistrationFixture:
    client: TestClient
    actor_id: str
    prepared: PrepareConsentRequest
    create: CreateChildRequest
    headers: dict[str, str]


class OnboardingTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.settings = ProductSettings(database_path=self.root / "state.sqlite3")
        self.now = datetime(2026, 11, 30, 8, tzinfo=UTC)

    def client(self) -> TestClient:
        return TestClient(
            create_app(
                SpeechService(NoSpeech(), self.root / "audio"),
                product_settings=self.settings,
                product_clock=lambda: self.now,
            ),
            base_url="https://testserver",
        )

    def prepared_fixture(self, *, nickname: str = "测试小星", model_improvement: bool = False) -> RegistrationFixture:
        self.settings = replace(self.settings, allow_synthetic_data=True)
        issued = provision_identity(self.settings, "事务操作者", (Role.GUARDIAN,), clock=lambda: self.now)
        profile = ChildProfile(nickname=nickname, age_years=6)
        grant = issue_synthetic_permission(self.settings, issued.user_id, profile, clock=lambda: self.now)
        payload = PrepareConsentRequest(
            operation_id=uuid4(),
            profile=profile,
            verification_ref=grant.verification_ref,
            policy_version=grant.policy_version,
            service=True,
            model_improvement=model_improvement,
        )
        client = self.client()
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        login = client.post("/api/v1/session/login", json={"credential": issued.credential}).json()
        headers = {"X-CSRF-Token": login["meta"]["csrfToken"], "Idempotency-Key": str(payload.operation_id)}
        response = client.post(
            "/api/v1/onboarding/consents", json=payload.model_dump(mode="json", by_alias=True), headers=headers
        )
        self.assertEqual(response.status_code, 201)
        create = CreateChildRequest(
            nickname=nickname,
            age_years=6,
            verification_ref=grant.verification_ref,
            consent_id=response.json()["data"]["consentId"],
        )
        return RegistrationFixture(client, issued.user_id, payload, create, headers)

    def test_children_cannot_be_read_without_an_authenticated_session(self) -> None:
        with self.client() as client:
            response = client.get("/api/v1/children")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"]["code"], "SESSION_EXPIRED")

    def test_new_guardian_has_no_inherited_children(self) -> None:
        issued = provision_identity(self.settings, "建档测试", (Role.GUARDIAN,), clock=lambda: self.now)
        with self.client() as client:
            response = client.post("/api/v1/session/login", json={"credential": issued.credential})
            self.assertEqual(response.status_code, 200)
            response = client.get("/api/v1/children")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"], [])
        self.assertFalse(response.json()["meta"]["hasMore"])

    def test_role_without_guardian_privilege_cannot_read_child_resources(self) -> None:
        issued = provision_identity(self.settings, "非监护身份", (Role.SUPPORT,), clock=lambda: self.now)
        with self.client() as client:
            client.post("/api/v1/session/login", json={"credential": issued.credential})
            response = client.get("/api/v1/children")
        self.assertEqual(response.status_code, 403)
        self.assertNotIn("data", response.json())

    def test_missing_approved_channel_does_not_invent_legal_documents(self) -> None:
        issued = provision_identity(self.settings, "待核验账号", (Role.GUARDIAN,), clock=lambda: self.now)
        with self.client() as client:
            client.post("/api/v1/session/login", json={"credential": issued.credential})
            response = client.get("/api/v1/onboarding/context")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["data"]["available"])
        self.assertEqual(response.json()["data"]["documents"], [])
        self.assertIsNone(response.json()["data"]["policyVersion"])

    def test_explicit_synthetic_mode_is_labeled_and_has_readable_test_documents(self) -> None:
        self.settings = replace(self.settings, allow_synthetic_data=True)
        issued = provision_identity(self.settings, "合成资料测试", (Role.GUARDIAN,), clock=lambda: self.now)
        with self.client() as client:
            client.post("/api/v1/session/login", json={"credential": issued.credential})
            response = client.get("/api/v1/onboarding/context")
        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        self.assertTrue(data["available"])
        self.assertEqual(data["dataOrigin"], "synthetic")
        self.assertIsNone(data["approvedAt"])
        self.assertTrue(data["rules"]["provisional"])
        self.assertEqual(len(data["documents"]), 3)
        self.assertTrue(all("真实儿童" in document["text"] for document in data["documents"]))

    def test_preparing_consent_does_not_create_child_or_guardian_records(self) -> None:
        self.settings = replace(self.settings, allow_synthetic_data=True)
        issued = provision_identity(self.settings, "建档操作者", (Role.GUARDIAN,), clock=lambda: self.now)
        profile = ChildProfile(nickname="测试小星", age_years=6)
        grant = issue_synthetic_permission(self.settings, issued.user_id, profile, clock=lambda: self.now)
        body = PrepareConsentRequest(
            operation_id=uuid4(),
            profile=profile,
            verification_ref=grant.verification_ref,
            policy_version=grant.policy_version,
            service=True,
        )
        with self.client() as client:
            login = client.post("/api/v1/session/login", json={"credential": issued.credential}).json()
            headers = {"X-CSRF-Token": login["meta"]["csrfToken"], "Idempotency-Key": str(body.operation_id)}
            response = client.post(
                "/api/v1/onboarding/consents", json=body.model_dump(mode="json", by_alias=True), headers=headers
            )
            self.assertEqual(response.status_code, 201)
            self.assertEqual(response.json()["data"]["status"], "prepared")
            self.assertEqual(client.get("/api/v1/children").json()["data"], [])
            self.assertEqual(client.get("/api/v1/me").json()["data"]["guardianChildIds"], [])
            operation = client.get(f"/api/v1/onboarding/operations/{body.operation_id}")
            self.assertEqual(operation.status_code, 200)
            self.assertEqual(operation.json()["data"]["status"], "prepared")
            self.assertIsNone(operation.json()["data"]["childId"])

    def test_validated_creation_commits_child_relation_and_only_chosen_consents(self) -> None:
        self.settings = replace(self.settings, allow_synthetic_data=True)
        issued = provision_identity(self.settings, "事务操作者", (Role.GUARDIAN,), clock=lambda: self.now)
        profile = ChildProfile(nickname="测试小星", age_years=6)
        grant = issue_synthetic_permission(self.settings, issued.user_id, profile, clock=lambda: self.now)
        prepare = PrepareConsentRequest(
            operation_id=uuid4(),
            profile=profile,
            verification_ref=grant.verification_ref,
            policy_version=grant.policy_version,
            service=True,
        )
        with self.client() as client:
            login = client.post("/api/v1/session/login", json={"credential": issued.credential}).json()
            headers = {"X-CSRF-Token": login["meta"]["csrfToken"], "Idempotency-Key": str(prepare.operation_id)}
            prepared = client.post(
                "/api/v1/onboarding/consents", json=prepare.model_dump(mode="json", by_alias=True), headers=headers
            )
            self.assertEqual(prepared.status_code, 201)
            body = CreateChildRequest(
                nickname=profile.nickname,
                age_years=profile.age_years,
                verification_ref=grant.verification_ref,
                consent_id=prepared.json()["data"]["consentId"],
            )
            response = client.post(
                "/api/v1/children", json=body.model_dump(mode="json", by_alias=True), headers=headers
            )
            self.assertEqual(response.status_code, 201)
            child = response.json()["data"]
            self.assertEqual(child["nickname"], "测试小星")
            self.assertEqual(child["createdBy"], issued.user_id)
            self.assertEqual(child["dataOrigin"], "synthetic")
            self.assertEqual(child["gender"], "undisclosed")
            self.assertEqual(child["revision"], 1)
            child_id = child["childId"]
            self.assertEqual(client.get(f"/api/v1/children/{child_id}").json()["data"]["childId"], child_id)
            self.assertEqual([item["childId"] for item in client.get("/api/v1/children").json()["data"]], [child_id])
            self.assertEqual(client.get("/api/v1/me").json()["data"]["guardianChildIds"], [child_id])
            consents = client.get(f"/api/v1/children/{child_id}/consents").json()["data"]
            self.assertEqual([item["purpose"] for item in consents], ["service"])
            self.assertEqual(consents[0]["guardianId"], issued.user_id)
            operation = client.get(f"/api/v1/onboarding/operations/{prepare.operation_id}").json()["data"]
            self.assertEqual(operation["status"], "completed")
            self.assertEqual(operation["childId"], child_id)

    def test_repeated_creation_returns_one_child_and_same_identity(self) -> None:
        fixture = self.prepared_fixture()
        first = fixture.client.post(
            "/api/v1/children", json=fixture.create.model_dump(mode="json", by_alias=True), headers=fixture.headers
        )
        second = fixture.client.post(
            "/api/v1/children", json=fixture.create.model_dump(mode="json", by_alias=True), headers=fixture.headers
        )
        self.assertEqual((first.status_code, second.status_code), (201, 201))
        self.assertEqual(first.json()["data"]["childId"], second.json()["data"]["childId"])
        self.assertEqual(len(fixture.client.get("/api/v1/children").json()["data"]), 1)

    def test_same_creation_key_with_changed_profile_is_rejected_without_more_children(self) -> None:
        fixture = self.prepared_fixture()
        first = fixture.client.post(
            "/api/v1/children", json=fixture.create.model_dump(mode="json", by_alias=True), headers=fixture.headers
        )
        self.assertEqual(first.status_code, 201)
        changed = fixture.create.model_copy(update={"nickname": "不同小星"})
        response = fixture.client.post(
            "/api/v1/children", json=changed.model_dump(mode="json", by_alias=True), headers=fixture.headers
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"]["code"], "IDEMPOTENCY_MISMATCH")
        self.assertEqual(len(fixture.client.get("/api/v1/children").json()["data"]), 1)

    def test_only_explicit_optional_purpose_is_saved(self) -> None:
        fixture = self.prepared_fixture(model_improvement=True)
        response = fixture.client.post(
            "/api/v1/children", json=fixture.create.model_dump(mode="json", by_alias=True), headers=fixture.headers
        )
        self.assertEqual(response.status_code, 201)
        consents = fixture.client.get(f"/api/v1/children/{response.json()['data']['childId']}/consents").json()["data"]
        self.assertEqual({record["purpose"] for record in consents}, {"service", "model_improvement"})

    def test_declined_service_and_forged_verification_never_prepare_a_new_operation(self) -> None:
        fixture = self.prepared_fixture()
        for changed, expected in (({"service": False}, 422), ({"verification_ref": str(uuid4())}, 403)):
            with self.subTest(changed=tuple(changed)):
                operation_id = uuid4()
                payload = fixture.prepared.model_copy(update={**changed, "operation_id": operation_id})
                response = fixture.client.post(
                    "/api/v1/onboarding/consents",
                    json=payload.model_dump(mode="json", by_alias=True),
                    headers={**fixture.headers, "Idempotency-Key": str(operation_id)},
                )
                self.assertEqual(response.status_code, expected)
                self.assertEqual(fixture.client.get(f"/api/v1/onboarding/operations/{operation_id}").status_code, 404)
        self.assertEqual(fixture.client.get("/api/v1/children").json()["data"], [])

    def test_expired_preparation_cannot_create_a_child(self) -> None:
        fixture = self.prepared_fixture()
        self.now += timedelta(minutes=11)
        response = fixture.client.post(
            "/api/v1/children", json=fixture.create.model_dump(mode="json", by_alias=True), headers=fixture.headers
        )
        self.assertEqual(response.status_code, 410)
        operation = fixture.client.get(f"/api/v1/onboarding/operations/{fixture.prepared.operation_id}").json()["data"]
        self.assertEqual(operation["status"], "expired")
        self.assertIsNone(operation["childId"])
        self.assertEqual(fixture.client.get("/api/v1/children").json()["data"], [])

    def test_csrf_and_field_errors_do_not_create_children_or_echo_private_values(self) -> None:
        fixture = self.prepared_fixture()
        payload = fixture.create.model_dump(mode="json", by_alias=True)
        response = fixture.client.post(
            "/api/v1/children", json=payload, headers={"Idempotency-Key": fixture.headers["Idempotency-Key"]}
        )
        self.assertEqual(response.status_code, 403)
        for changed, field in (
            ({"ageYears": 6.5}, "ageYears"),
            ({"nickname": "  "}, "nickname"),
            ({"diagnosis": "private-diagnosis"}, "request"),
        ):
            with self.subTest(field=field):
                response = fixture.client.post("/api/v1/children", json={**payload, **changed}, headers=fixture.headers)
                self.assertEqual(response.status_code, 422)
                self.assertIn(field, {error["field"] for error in response.json()["error"]["fieldErrors"]})
                self.assertNotIn("private-diagnosis", response.text)
                self.assertNotIn(fixture.create.verification_ref, response.text)
        self.assertEqual(fixture.client.get("/api/v1/children").json()["data"], [])

    def test_other_guardian_cannot_read_child_or_resume_another_operation(self) -> None:
        fixture = self.prepared_fixture()
        response = fixture.client.post(
            "/api/v1/children", json=fixture.create.model_dump(mode="json", by_alias=True), headers=fixture.headers
        )
        self.assertEqual(response.status_code, 201)
        child_id = response.json()["data"]["childId"]
        issued = provision_identity(self.settings, "另一监护人", (Role.GUARDIAN,), clock=lambda: self.now)
        login = fixture.client.post("/api/v1/session/login", json={"credential": issued.credential}).json()
        self.assertEqual(fixture.client.get("/api/v1/children").json()["data"], [])
        self.assertEqual(fixture.client.get(f"/api/v1/children/{child_id}").status_code, 404)
        self.assertEqual(fixture.client.get(f"/api/v1/children/{child_id}/consents").status_code, 404)
        self.assertEqual(
            fixture.client.get(f"/api/v1/onboarding/operations/{fixture.prepared.operation_id}").status_code, 404
        )
        response = fixture.client.post(
            "/api/v1/children",
            json=fixture.create.model_dump(mode="json", by_alias=True),
            headers={**fixture.headers, "X-CSRF-Token": login["meta"]["csrfToken"]},
        )
        self.assertEqual(response.status_code, 404)

    def test_default_configuration_does_not_expose_existing_synthetic_children(self) -> None:
        fixture = self.prepared_fixture()
        response = fixture.client.post(
            "/api/v1/children", json=fixture.create.model_dump(mode="json", by_alias=True), headers=fixture.headers
        )
        self.assertEqual(response.status_code, 201)
        child_id = response.json()["data"]["childId"]
        self.assertNotIn("expression.audio", response.json()["data"]["capabilities"])
        self.settings = replace(self.settings, allow_synthetic_data=False)
        issued = issue_credential(self.settings, fixture.actor_id, clock=lambda: self.now)
        with self.client() as client:
            login = client.post("/api/v1/session/login", json={"credential": issued.credential})
            self.assertEqual(login.status_code, 200)
            self.assertEqual(login.json()["data"]["guardianChildIds"], [])
            self.assertEqual(client.get("/api/v1/children").json()["data"], [])
            self.assertEqual(client.get(f"/api/v1/children/{child_id}").status_code, 404)

    def test_parallel_retries_create_only_one_child(self) -> None:
        fixture = self.prepared_fixture()

        def submit() -> tuple[int, str | None]:
            response = fixture.client.post(
                "/api/v1/children", json=fixture.create.model_dump(mode="json", by_alias=True), headers=fixture.headers
            )
            return int(response.status_code), str(
                response.json()["data"]["childId"]
            ) if response.status_code == 201 else None

        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(lambda _: submit(), range(4)))
        self.assertEqual([status for status, _ in results], [201, 201, 201, 201])
        self.assertEqual(len({child_id for _, child_id in results}), 1)
        self.assertEqual(len(fixture.client.get("/api/v1/children").json()["data"]), 1)

    def test_child_list_paginates_without_duplicates_and_keeps_search_scope(self) -> None:
        fixture = self.prepared_fixture()
        created = fixture.client.post(
            "/api/v1/children", json=fixture.create.model_dump(mode="json", by_alias=True), headers=fixture.headers
        )
        self.assertEqual(created.status_code, 201)
        profile = ChildProfile(nickname="第二测试星", age_years=7)
        grant = issue_synthetic_permission(self.settings, fixture.actor_id, profile, clock=lambda: self.now)
        payload = PrepareConsentRequest(
            operation_id=uuid4(),
            profile=profile,
            verification_ref=grant.verification_ref,
            policy_version=grant.policy_version,
            service=True,
        )
        headers = {**fixture.headers, "Idempotency-Key": str(payload.operation_id)}
        prepared = fixture.client.post(
            "/api/v1/onboarding/consents", json=payload.model_dump(mode="json", by_alias=True), headers=headers
        )
        self.assertEqual(prepared.status_code, 201)
        body = CreateChildRequest(
            nickname=profile.nickname,
            age_years=profile.age_years,
            verification_ref=grant.verification_ref,
            consent_id=prepared.json()["data"]["consentId"],
        )
        self.assertEqual(
            fixture.client.post(
                "/api/v1/children", json=body.model_dump(mode="json", by_alias=True), headers=headers
            ).status_code,
            201,
        )
        first = fixture.client.get("/api/v1/children", params={"limit": 1}).json()
        self.assertEqual(len(first["data"]), 1)
        self.assertTrue(first["meta"]["hasMore"])
        second = fixture.client.get(
            "/api/v1/children", params={"limit": 1, "cursor": first["meta"]["nextCursor"]}
        ).json()
        self.assertEqual(len(second["data"]), 1)
        self.assertFalse(second["meta"]["hasMore"])
        self.assertNotEqual(first["data"][0]["childId"], second["data"][0]["childId"])
        search = fixture.client.get("/api/v1/children", params={"q": "第二"}).json()
        self.assertEqual([child["nickname"] for child in search["data"]], ["第二测试星"])
        changed_scope = fixture.client.get(
            "/api/v1/children", params={"q": "第二", "cursor": first["meta"]["nextCursor"]}
        )
        self.assertEqual(changed_scope.status_code, 422)

    def test_identifier_collision_rolls_back_child_and_preserves_permission_for_retry(self) -> None:
        fixture = self.prepared_fixture()
        fixed = UUID("11111111-1111-4111-8111-111111111111")
        with patch("shenban.product.children.onboarding.service.uuid4", return_value=fixed):
            first = fixture.client.post(
                "/api/v1/children", json=fixture.create.model_dump(mode="json", by_alias=True), headers=fixture.headers
            )
        self.assertEqual(first.status_code, 201)
        profile = ChildProfile(nickname="第二测试星", age_years=7)
        grant = issue_synthetic_permission(self.settings, fixture.actor_id, profile, clock=lambda: self.now)
        payload = PrepareConsentRequest(
            operation_id=uuid4(),
            profile=profile,
            verification_ref=grant.verification_ref,
            policy_version=grant.policy_version,
            service=True,
        )
        headers = {"X-CSRF-Token": fixture.headers["X-CSRF-Token"], "Idempotency-Key": str(payload.operation_id)}
        prepared = fixture.client.post(
            "/api/v1/onboarding/consents", json=payload.model_dump(mode="json", by_alias=True), headers=headers
        )
        self.assertEqual(prepared.status_code, 201)
        body = CreateChildRequest(
            nickname=profile.nickname,
            age_years=profile.age_years,
            verification_ref=grant.verification_ref,
            consent_id=prepared.json()["data"]["consentId"],
        )
        with patch("shenban.product.children.onboarding.service.uuid4", return_value=fixed):
            failed = fixture.client.post(
                "/api/v1/children", json=body.model_dump(mode="json", by_alias=True), headers=headers
            )
        self.assertEqual(failed.status_code, 409)
        self.assertEqual(len(fixture.client.get("/api/v1/children").json()["data"]), 1)
        operation = fixture.client.get(f"/api/v1/onboarding/operations/{payload.operation_id}").json()["data"]
        self.assertEqual(operation["status"], "prepared")
        recovered = fixture.client.post(
            "/api/v1/children", json=body.model_dump(mode="json", by_alias=True), headers=headers
        )
        self.assertEqual(recovered.status_code, 201)
        self.assertEqual(len(fixture.client.get("/api/v1/children").json()["data"]), 2)
