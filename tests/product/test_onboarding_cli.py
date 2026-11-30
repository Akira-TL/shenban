import os
import stat
import subprocess
import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from shenban.api.app import create_app
from shenban.api.models import ModelChoice, Recognition
from shenban.api.service import SpeechService
from shenban.product.children.models import ChildProfile, PrepareConsentRequest
from shenban.product.database import ProductSettings
from shenban.product.identity import provision_identity
from shenban.product.identity.models import Role

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class NoSpeech:
    def recognize(self, path: Path, model: ModelChoice) -> Recognition:
        raise AssertionError("合成建档许可请求不得调用语音模型")


class OnboardingCliTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.settings = ProductSettings(database_path=self.root / "state.sqlite3", allow_synthetic_data=True)
        self.actor = provision_identity(self.settings, "合成资料命令行测试", (Role.GUARDIAN,))
        self.profile = ChildProfile(nickname="合成小星", age_years=6)
        self.profile_path = self.root / "fictional-profile.json"
        self.profile_path.write_text(self.profile.model_dump_json(by_alias=True), encoding="utf-8")
        self.output = self.root / "permission.txt"
        self.now = datetime.now(UTC)

    def run_cli(
        self, *extra: str, enabled: str = "1", script: bool = False, umask: int = -1
    ) -> subprocess.CompletedProcess[str]:
        environment = os.environ.copy()
        environment["SHENBAN_PRODUCT_DATABASE"] = str(self.settings.database_path)
        environment["SHENBAN_ALLOW_SYNTHETIC_DATA"] = enabled
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        command = (
            ["bash", str(PROJECT_ROOT / "scripts/product/onboarding.sh")]
            if script
            else [
                "uv",
                "run",
                "--no-cache",
                "--offline",
                "--frozen",
                "--no-sync",
                "-m",
                "shenban.product.onboarding_cli",
            ]
        )
        return subprocess.run(
            [
                *command,
                "--user-id",
                self.actor.user_id,
                "--profile-json",
                str(self.profile_path),
                "--permission-output",
                str(self.output),
                *extra,
            ],
            cwd=self.root if script else PROJECT_ROOT,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
            umask=umask,
        )

    def test_cli_writes_private_reference_without_echoing_it(self) -> None:
        result = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        reference = self.output.read_text(encoding="utf-8").strip()
        self.assertEqual(str(UUID(reference)), reference)
        self.assertEqual(stat.S_IMODE(self.output.stat().st_mode), 0o600)
        self.assertNotIn(reference, result.stdout + result.stderr)
        self.assertNotIn(self.profile.nickname, result.stdout + result.stderr)
        self.assertIn(str(self.output), result.stdout)

    def test_explicit_synthetic_switch_is_required(self) -> None:
        for value in ("0", "", "true"):
            with self.subTest(value=value):
                result = self.run_cli(enabled=value)
                self.assertEqual(result.returncode, 2)
                self.assertIn("SHENBAN_ALLOW_SYNTHETIC_DATA=1", result.stderr)
                self.assertFalse(self.output.exists())

    def test_existing_account_is_required(self) -> None:
        result = self.run_cli("--user-id", str(uuid4()))
        self.assertEqual(result.returncode, 2)
        self.assertIn("签发被拒绝", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(self.output.exists())

    def test_account_without_guardian_role_is_rejected(self) -> None:
        support = provision_identity(self.settings, "合成资料无权账号", (Role.SUPPORT,))
        result = self.run_cli("--user-id", support.user_id)
        self.assertEqual(result.returncode, 2)
        self.assertIn("签发被拒绝", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(self.output.exists())

    def test_script_works_from_another_directory_and_keeps_the_switch_required(self) -> None:
        disabled = self.run_cli(script=True, enabled="0")
        self.assertEqual(disabled.returncode, 2)
        self.assertFalse(self.output.exists())
        result = self.run_cli(script=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        reference = self.output.read_text(encoding="utf-8").strip()
        self.assertEqual(str(UUID(reference)), reference)
        self.assertNotIn(reference, result.stdout + result.stderr)

    def test_private_file_permissions_hold_with_a_permissive_umask(self) -> None:
        result = self.run_cli(umask=0)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(stat.S_IMODE(self.output.stat().st_mode), 0o600)

    def test_missing_input_or_output_directory_does_not_leave_a_permission_file(self) -> None:
        missing = self.run_cli("--profile-json", str(self.root / "missing.json"))
        self.assertEqual(missing.returncode, 2)
        self.assertFalse(self.output.exists())
        absent_directory = self.root / "not-created"
        result = self.run_cli("--permission-output", str(absent_directory / "permission.txt"))
        self.assertEqual(result.returncode, 2)
        self.assertFalse(absent_directory.exists())

    def test_cli_does_not_overwrite_an_existing_file(self) -> None:
        self.output.write_text("已有文件必须保留\n", encoding="utf-8")
        self.output.chmod(0o640)
        result = self.run_cli()
        self.assertEqual(result.returncode, 2)
        self.assertEqual(self.output.read_text(encoding="utf-8"), "已有文件必须保留\n")
        self.assertEqual(stat.S_IMODE(self.output.stat().st_mode), 0o640)

    def test_cli_does_not_follow_a_dangling_output_symlink(self) -> None:
        destination = self.root / "must-not-create.txt"
        self.output.symlink_to(destination)
        result = self.run_cli()
        self.assertEqual(result.returncode, 2)
        self.assertTrue(self.output.is_symlink())
        self.assertFalse(destination.exists())

    def test_profile_requires_strong_types_and_rejects_unapproved_fields(self) -> None:
        for payload in (
            '{"nickname":"合成资料标记","ageYears":"6"}',
            '{"nickname":"合成资料标记","ageYears":true}',
            '{"nickname":"合成资料标记","ageYears":6,"verified":true}',
            '{"nickname":"合成资料标记","ageYears":6,"dataOrigin":"real"}',
            "合成资料标记：不是JSON",
        ):
            with self.subTest(payload=payload):
                self.profile_path.write_text(payload, encoding="utf-8")
                result = self.run_cli()
                self.assertEqual(result.returncode, 2)
                self.assertNotIn("合成资料标记", result.stdout + result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertFalse(self.output.exists())

    def test_profile_policy_error_removes_the_new_output_file(self) -> None:
        self.profile_path.write_text('{"nickname":"合成测试","ageYears":99}', encoding="utf-8")
        result = self.run_cli()
        self.assertEqual(result.returncode, 2)
        self.assertIn("签发被拒绝", result.stderr)
        self.assertFalse(self.output.exists())

    def test_unavailable_database_removes_the_output_and_reports_a_safe_error(self) -> None:
        self.settings = replace(self.settings, database_path=self.root)
        result = self.run_cli()
        self.assertEqual(result.returncode, 2)
        self.assertIn("本机许可存储不可用", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse(self.output.exists())

    def client(self) -> TestClient:
        return TestClient(
            create_app(
                SpeechService(NoSpeech(), self.root / "audio"),
                product_settings=self.settings,
                product_clock=lambda: self.now,
            ),
            base_url="https://testserver",
        )

    def test_cli_permission_is_accepted_only_for_its_exact_profile_and_expires(self) -> None:
        result = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        reference = self.output.read_text(encoding="utf-8").strip()
        with self.client() as client:
            login = client.post("/api/v1/session/login", json={"credential": self.actor.credential})
            self.assertEqual(login.status_code, 200)
            token = login.json()["meta"]["csrfToken"]
            context = client.get("/api/v1/onboarding/context").json()["data"]
            request = PrepareConsentRequest(
                operation_id=uuid4(),
                profile=self.profile,
                verification_ref=reference,
                policy_version=context["policyVersion"],
                service=True,
            )
            headers = {"X-CSRF-Token": token, "Idempotency-Key": str(uuid4())}
            response = client.post(
                "/api/v1/onboarding/consents",
                json=request.model_dump(mode="json", by_alias=True),
                headers=headers,
            )
            self.assertEqual(response.status_code, 201)
            different_profile = request.model_copy(
                update={"operation_id": uuid4(), "profile": ChildProfile(nickname="另一个合成", age_years=6)}
            )
            headers["Idempotency-Key"] = str(uuid4())
            response = client.post(
                "/api/v1/onboarding/consents",
                json=different_profile.model_dump(mode="json", by_alias=True),
                headers=headers,
            )
            self.assertEqual(response.status_code, 403)
            other = provision_identity(self.settings, "其他合成资料账号", (Role.GUARDIAN,))
            with self.client() as other_client:
                other_login = other_client.post("/api/v1/session/login", json={"credential": other.credential})
                self.assertEqual(other_login.status_code, 200)
                other_request = request.model_copy(update={"operation_id": uuid4()})
                response = other_client.post(
                    "/api/v1/onboarding/consents",
                    json=other_request.model_dump(mode="json", by_alias=True),
                    headers={
                        "X-CSRF-Token": other_login.json()["meta"]["csrfToken"],
                        "Idempotency-Key": str(uuid4()),
                    },
                )
                self.assertEqual(response.status_code, 403)
            self.now += timedelta(minutes=31)
            headers["Idempotency-Key"] = str(uuid4())
            expired = request.model_copy(update={"operation_id": uuid4()})
            response = client.post(
                "/api/v1/onboarding/consents",
                json=expired.model_dump(mode="json", by_alias=True),
                headers=headers,
            )
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.json()["error"]["code"], "GRANT_DENIED")
            self.assertEqual(client.get("/api/v1/children").json()["data"], [])


if __name__ == "__main__":
    unittest.main()
