import tempfile
import unittest
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from threading import Event
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from PIL import Image, PngImagePlugin

from shenban.api.app import create_app
from shenban.api.models import ModelChoice, Recognition
from shenban.api.service import SpeechService
from shenban.product.access import ProductAccess
from shenban.product.children.models import ChildProfile, ChildView, CreateChildRequest, PrepareConsentRequest
from shenban.product.children.onboarding.fixtures import issue_synthetic_permission
from shenban.product.database import ProductSettings, connect
from shenban.product.deletion_requests import worker as deletion_worker
from shenban.product.identity import issue_credential, provision_identity
from shenban.product.identity.models import Role
from tests.product.deletion_requests.support import REQUESTS, wait_for_deletion
from tests.product.support import ChildFixture


class NoSpeech:
    def recognize(self, path: Path, model: ModelChoice) -> Recognition:
        raise AssertionError("头像接口不得调用语音模型")


@dataclass(frozen=True)
class UploadFixture:
    client: TestClient
    actor_id: str
    profile: ChildProfile
    consent_id: str
    operation_id: UUID
    csrf_token: str
    verification_ref: str

    def headers(self, key: str = "photo-upload") -> dict[str, str]:
        return {
            "X-CSRF-Token": self.csrf_token,
            "Idempotency-Key": key,
            "X-Onboarding-Consent": self.consent_id,
        }


def jpeg_with_orientation_and_metadata() -> bytes:
    picture = Image.new("RGB", (400, 200), "red")
    picture.paste(Image.new("RGB", (200, 200), "blue"), (200, 0))
    exif = Image.Exif()
    exif[274] = 6
    exif[270] = "fictional-source-only"
    output = BytesIO()
    picture.save(output, format="JPEG", exif=exif)
    return output.getvalue()


class AvatarAssetTests(unittest.TestCase):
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

    def prepared_fixture(self) -> UploadFixture:
        issued = provision_identity(self.settings, "虚构头像测试", (Role.GUARDIAN,), clock=lambda: self.now)
        profile = ChildProfile(nickname="测试头像星", age_years=6)
        permit = issue_synthetic_permission(self.settings, issued.user_id, profile, clock=lambda: self.now)
        client = self.client()
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        login = client.post("/api/v1/session/login", json={"credential": issued.credential})
        self.assertEqual(login.status_code, 200)
        csrf = str(login.json()["meta"]["csrfToken"])
        body = PrepareConsentRequest(
            operation_id=uuid4(),
            profile=profile,
            verification_ref=permit.verification_ref,
            policy_version=permit.policy_version,
            service=True,
        )
        prepared = client.post(
            "/api/v1/onboarding/consents",
            json=body.model_dump(mode="json", by_alias=True),
            headers={"X-CSRF-Token": csrf, "Idempotency-Key": str(body.operation_id)},
        )
        self.assertEqual(prepared.status_code, 201)
        return UploadFixture(
            client,
            issued.user_id,
            profile,
            prepared.json()["data"]["consentId"],
            body.operation_id,
            csrf,
            permit.verification_ref,
        )

    def test_unauthenticated_avatar_upload_is_rejected_before_file_processing(self) -> None:
        with self.client() as client:
            response = client.post("/api/v1/assets/avatar", files={"file": ("test.png", b"invalid", "image/png")})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"]["code"], "SESSION_EXPIRED")

    def test_valid_upload_rotates_pixels_strips_metadata_and_returns_actual_webp(self) -> None:
        fixture = self.prepared_fixture()
        response = fixture.client.post(
            "/api/v1/assets/avatar",
            files={"file": ("test.jpg", jpeg_with_orientation_and_metadata(), "image/jpeg")},
            headers=fixture.headers(),
        )
        self.assertEqual(response.status_code, 201)
        result = response.json()["data"]
        self.assertEqual((result["width"], result["height"]), (512, 512))
        self.assertLessEqual(result["byteSize"], 800 * 1024)
        self.assertEqual(result["dataOrigin"], "synthetic")
        image_response = fixture.client.get(f"/api/v1/assets/avatar/{result['assetId']}")
        self.assertEqual(image_response.status_code, 200)
        self.assertEqual(image_response.headers["content-type"], "image/webp")
        self.assertEqual(image_response.headers["cache-control"], "no-store")
        self.assertEqual(image_response.headers["x-content-type-options"], "nosniff")
        self.assertEqual(len(image_response.content), result["byteSize"])
        with Image.open(BytesIO(image_response.content)) as image:
            image.load()
            self.assertEqual(image.format, "WEBP")
            self.assertEqual(image.size, (512, 512))
            self.assertFalse(image.getexif())
            self.assertNotIn("icc_profile", image.info)
            rgb = image.convert("RGB")
            top = rgb.getpixel((256, 32))
            bottom = rgb.getpixel((256, 480))
            self.assertIsInstance(top, tuple)
            self.assertIsInstance(bottom, tuple)
            if isinstance(top, tuple) and isinstance(bottom, tuple):
                self.assertGreater(top[0], top[2])
                self.assertGreater(bottom[2], bottom[0])
        self.assertEqual(fixture.client.get("/api/v1/children").json()["data"], [])

    def test_uploaded_avatar_binds_to_actual_child_and_survives_candidate_expiry(self) -> None:
        fixture = self.prepared_fixture()
        response = fixture.client.post(
            "/api/v1/assets/avatar",
            files={"file": ("test.jpg", jpeg_with_orientation_and_metadata(), "image/jpeg")},
            headers=fixture.headers(),
        )
        self.assertEqual(response.status_code, 201)
        asset_id = response.json()["data"]["assetId"]
        body = CreateChildRequest(
            nickname=fixture.profile.nickname,
            age_years=fixture.profile.age_years,
            avatar_asset_id=asset_id,
            verification_ref=fixture.verification_ref,
            consent_id=fixture.consent_id,
        )
        created = fixture.client.post(
            "/api/v1/children",
            json=body.model_dump(mode="json", by_alias=True),
            headers={"X-CSRF-Token": fixture.csrf_token, "Idempotency-Key": str(fixture.operation_id)},
        )
        self.assertEqual(created.status_code, 201)
        child_id = created.json()["data"]["childId"]
        self.assertEqual(created.json()["data"]["avatarAssetId"], asset_id)
        self.now += timedelta(minutes=11)
        self.assertEqual(fixture.client.get(f"/api/v1/children/{child_id}").json()["data"]["avatarAssetId"], asset_id)
        self.assertEqual(fixture.client.get(f"/api/v1/assets/avatar/{asset_id}").status_code, 200)

    def test_whole_child_erasure_blocks_old_reads_and_removes_selected_and_unused_photos(self) -> None:
        fixture = self.prepared_fixture()
        photos: list[str] = []
        for _ in range(2):
            upload = fixture.client.post(
                "/api/v1/assets/avatar",
                files={"file": ("test.jpg", jpeg_with_orientation_and_metadata(), "image/jpeg")},
                headers=fixture.headers(str(uuid4())),
            )
            self.assertEqual(upload.status_code, 201, upload.text)
            photos.append(upload.json()["data"]["assetId"])
        body = CreateChildRequest(
            nickname=fixture.profile.nickname,
            age_years=fixture.profile.age_years,
            avatar_asset_id=photos[0],
            verification_ref=fixture.verification_ref,
            consent_id=fixture.consent_id,
        )
        created = fixture.client.post(
            "/api/v1/children",
            json=body.model_dump(mode="json", by_alias=True),
            headers={"X-CSRF-Token": fixture.csrf_token, "Idempotency-Key": str(fixture.operation_id)},
        )
        self.assertEqual(created.status_code, 201, created.text)
        child = ChildView.model_validate(created.json()["data"])
        owner = ChildFixture(fixture.client, fixture.actor_id, fixture.csrf_token, child)
        paths = [self.root / "avatars" / f"{asset}.webp" for asset in photos]
        self.assertTrue(all(path.is_file() for path in paths))
        consent = owner.client.get(f"/api/v1/children/{child.child_id}/consents").json()["data"][0]["consentId"]
        witness = f"/api/v1/consents/{consent}/policy"
        self.assertEqual(owner.client.get(witness).status_code, 200)
        scope = {"childId": child.child_id, "resourceTypes": ["child_profile"]}
        fresh = issue_credential(self.settings, owner.actor_id, clock=lambda: self.now).credential
        confirmed = owner.client.post(
            REQUESTS + "/verification", json={**scope, "credential": fresh}, headers=owner.headers()
        )
        self.assertEqual(confirmed.status_code, 201, confirmed.text)
        proof = confirmed.json()["data"]["guardianProofRef"]
        entered, release = Event(), Event()
        actual = deletion_worker.process

        def delayed(access: ProductAccess, identifier: str) -> None:
            entered.set()
            if release.wait(8):
                actual(access, identifier)

        with patch.object(deletion_worker, "process", side_effect=delayed):
            try:
                accepted = owner.client.post(
                    REQUESTS,
                    json={**scope, "reason": "合成头像及档案处置", "guardianProofRef": proof},
                    headers=owner.headers(),
                )
                self.assertEqual(accepted.status_code, 202, accepted.text)
                job_id = UUID(accepted.json()["data"]["job"]["jobId"])
                self.assertTrue(entered.wait(5))
                self.assertEqual(owner.client.get(f"/api/v1/children/{child.child_id}").status_code, 404)
                self.assertEqual(owner.client.get(witness).status_code, 404)
                self.assertEqual(
                    owner.client.get(f"/api/v1/onboarding/operations/{fixture.operation_id}").status_code, 404
                )
                self.assertIn(owner.client.get(f"/api/v1/assets/avatar/{photos[0]}").status_code, (403, 404, 410))
                self.assertTrue(all(path.is_file() for path in paths))
            finally:
                release.set()
            receipt = wait_for_deletion(self, owner, job_id)
        self.assertEqual(receipt.status, "succeeded", receipt.error_code)
        assert receipt.child_disposition is not None
        self.assertEqual(receipt.child_disposition.avatar_assets_disposed, 2)
        self.assertTrue(all(not path.exists() for path in paths))
        with connect(self.settings) as connection:
            self.assertFalse(connection.execute("PRAGMA foreign_key_check").fetchall())
            self.assertEqual(connection.execute("SELECT count(*) FROM product_avatar_uploads").fetchone()[0], 0)

    def test_retry_keeps_one_asset_and_changed_content_is_rejected(self) -> None:
        fixture = self.prepared_fixture()
        source = jpeg_with_orientation_and_metadata()
        first = fixture.client.post(
            "/api/v1/assets/avatar", files={"file": ("test.jpg", source, "image/jpeg")}, headers=fixture.headers()
        )
        self.assertEqual(first.status_code, 201)
        self.now += timedelta(seconds=10)
        second = fixture.client.post(
            "/api/v1/assets/avatar", files={"file": ("test.jpg", source, "image/jpeg")}, headers=fixture.headers()
        )
        self.assertEqual(second.status_code, 201)
        self.assertEqual(first.json()["data"]["assetId"], second.json()["data"]["assetId"])
        other = BytesIO()
        Image.new("RGB", (32, 32), "green").save(other, format="PNG")
        changed = fixture.client.post(
            "/api/v1/assets/avatar",
            files={"file": ("other.png", other.getvalue(), "image/png")},
            headers=fixture.headers(),
        )
        self.assertEqual(changed.status_code, 409)

    def test_other_actor_cannot_read_or_use_candidate_and_expiry_really_blocks_access(self) -> None:
        fixture = self.prepared_fixture()
        upload = fixture.client.post(
            "/api/v1/assets/avatar",
            files={"file": ("test.jpg", jpeg_with_orientation_and_metadata(), "image/jpeg")},
            headers=fixture.headers(),
        )
        self.assertEqual(upload.status_code, 201)
        asset_id = upload.json()["data"]["assetId"]
        other = provision_identity(self.settings, "另一个虚构账号", (Role.GUARDIAN,), clock=lambda: self.now)
        with self.client() as client:
            login = client.post("/api/v1/session/login", json={"credential": other.credential})
            self.assertEqual(login.status_code, 200)
            self.assertEqual(client.get(f"/api/v1/assets/avatar/{asset_id}").status_code, 404)
            response = client.post(
                "/api/v1/assets/avatar",
                files={"file": ("test.jpg", jpeg_with_orientation_and_metadata(), "image/jpeg")},
                headers={**fixture.headers(), "X-CSRF-Token": login.json()["meta"]["csrfToken"]},
            )
            self.assertEqual(response.status_code, 404)
        self.now += timedelta(minutes=11)
        self.assertEqual(fixture.client.get(f"/api/v1/assets/avatar/{asset_id}").status_code, 410)
        response = fixture.client.post(
            "/api/v1/assets/avatar",
            files={"file": ("test.jpg", jpeg_with_orientation_and_metadata(), "image/jpeg")},
            headers=fixture.headers(),
        )
        self.assertEqual(response.status_code, 410)
        self.assertEqual(fixture.client.get("/api/v1/children").json()["data"], [])

    def test_avatar_route_accepts_valid_large_input_then_removes_metadata(self) -> None:
        fixture = self.prepared_fixture()
        output = BytesIO()
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text("test-padding", "x" * (2 * 1024 * 1024))
        Image.new("RGBA", (32, 32), (0, 0, 255, 128)).save(output, format="PNG", pnginfo=metadata)
        self.assertGreater(len(output.getvalue()), 1_100_000)
        response = fixture.client.post(
            "/api/v1/assets/avatar",
            files={"file": ("large.png", output.getvalue(), "image/png")},
            headers=fixture.headers(),
        )
        self.assertEqual(response.status_code, 201)
        self.assertLessEqual(response.json()["data"]["byteSize"], 800 * 1024)
        data = fixture.client.get(f"/api/v1/assets/avatar/{response.json()['data']['assetId']}")
        self.assertEqual(data.status_code, 200)
        with Image.open(BytesIO(data.content)) as image:
            self.assertNotIn("test-padding", image.info)

    def test_invalid_or_oversized_inputs_never_create_children(self) -> None:
        fixture = self.prepared_fixture()
        animated = BytesIO()
        Image.new("RGB", (16, 16), "red").save(
            animated,
            format="WEBP",
            save_all=True,
            append_images=[Image.new("RGB", (16, 16), "blue")],
            duration=100,
            loop=0,
        )
        cases = (
            (b"", "image/png", 422),
            (b'<svg xmlns="http://www.w3.org/2000/svg"/>', "image/png", 422),
            (jpeg_with_orientation_and_metadata(), "image/png", 415),
            (animated.getvalue(), "image/webp", 422),
            (b"x" * (5 * 1024 * 1024 + 1), "image/png", 413),
            (b"x" * (6 * 1024 * 1024), "image/png", 413),
        )
        for index, (payload, content_type, expected) in enumerate(cases):
            with self.subTest(case=index):
                response = fixture.client.post(
                    "/api/v1/assets/avatar",
                    files={"file": ("test", payload, content_type)},
                    headers=fixture.headers(f"rejected-{index}"),
                )
                self.assertEqual(response.status_code, expected)
                self.assertNotIn("data", response.json())
                self.assertIn("error", response.json())
        self.assertEqual(fixture.client.get("/api/v1/children").json()["data"], [])

    def test_unknown_avatar_rolls_back_registration_and_allows_valid_retry(self) -> None:
        fixture = self.prepared_fixture()
        invalid = CreateChildRequest(
            nickname=fixture.profile.nickname,
            age_years=fixture.profile.age_years,
            avatar_asset_id=str(uuid4()),
            verification_ref=fixture.verification_ref,
            consent_id=fixture.consent_id,
        )
        headers = {"X-CSRF-Token": fixture.csrf_token, "Idempotency-Key": str(fixture.operation_id)}
        rejected = fixture.client.post(
            "/api/v1/children", json=invalid.model_dump(mode="json", by_alias=True), headers=headers
        )
        self.assertEqual(rejected.status_code, 404)
        self.assertEqual(fixture.client.get("/api/v1/children").json()["data"], [])
        status = fixture.client.get(f"/api/v1/onboarding/operations/{fixture.operation_id}").json()["data"]
        self.assertEqual(status["status"], "prepared")
        self.assertIsNone(status["childId"])
        valid = invalid.model_copy(update={"avatar_asset_id": None})
        retried = fixture.client.post(
            "/api/v1/children", json=valid.model_dump(mode="json", by_alias=True), headers=headers
        )
        self.assertEqual(retried.status_code, 201)
        self.assertIsNone(retried.json()["data"]["avatarAssetId"])

    def test_same_upload_can_be_replayed_after_its_child_is_created(self) -> None:
        fixture = self.prepared_fixture()
        source = jpeg_with_orientation_and_metadata()
        first = fixture.client.post(
            "/api/v1/assets/avatar", files={"file": ("test.jpg", source, "image/jpeg")}, headers=fixture.headers()
        )
        self.assertEqual(first.status_code, 201)
        asset_id = first.json()["data"]["assetId"]
        body = CreateChildRequest(
            nickname=fixture.profile.nickname,
            age_years=fixture.profile.age_years,
            avatar_asset_id=asset_id,
            verification_ref=fixture.verification_ref,
            consent_id=fixture.consent_id,
        )
        created = fixture.client.post(
            "/api/v1/children",
            json=body.model_dump(mode="json", by_alias=True),
            headers={"X-CSRF-Token": fixture.csrf_token, "Idempotency-Key": str(fixture.operation_id)},
        )
        self.assertEqual(created.status_code, 201)
        self.now += timedelta(minutes=1)
        replayed = fixture.client.post(
            "/api/v1/assets/avatar", files={"file": ("test.jpg", source, "image/jpeg")}, headers=fixture.headers()
        )
        self.assertEqual(replayed.status_code, 201)
        self.assertEqual(replayed.json()["data"]["assetId"], asset_id)
        self.assertEqual(len(fixture.client.get("/api/v1/children").json()["data"]), 1)
