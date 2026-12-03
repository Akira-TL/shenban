import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from shenban.api.app import create_app
from shenban.api.models import ModelChoice, Recognition
from shenban.api.service import SpeechService
from shenban.product.database import ProductSettings, connect
from shenban.product.identity import issue_credential, provision_identity
from shenban.product.identity.models import Role


class NoSpeech:
    def recognize(self, path: Path, model: ModelChoice) -> Recognition:
        raise AssertionError("身份请求不得调用语音模型")


class IdentityTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.service = SpeechService(NoSpeech(), self.root / "audio")
        self.settings = ProductSettings(database_path=self.root / "state.sqlite3")
        self.now = datetime(2026, 11, 30, 8, tzinfo=UTC)

    def client(self) -> TestClient:
        return TestClient(
            create_app(self.service, product_settings=self.settings, product_clock=lambda: self.now),
            base_url="https://testserver",
        )

    def issue(self, name: str = "验证账号") -> str:
        return provision_identity(self.settings, name, (Role.GUARDIAN,), clock=lambda: self.now).credential

    def test_anonymous_identity_request_is_rejected(self) -> None:
        with self.client() as client:
            response = client.get("/api/v1/me")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"]["code"], "SESSION_EXPIRED")
        self.assertNotIn("data", response.json())

    def test_controlled_login_restores_persisted_identity(self) -> None:
        issued = provision_identity(self.settings, "受控测试家长", (Role.GUARDIAN,), clock=lambda: self.now)
        with self.client() as client:
            response = client.post("/api/v1/session/login", json={"credential": issued.credential})
            self.assertEqual(response.status_code, 200)
            identity = response.json()["data"]
            self.assertEqual(identity["userId"], issued.user_id)
            self.assertEqual(identity["displayName"], "受控测试家长")
            self.assertEqual(identity["identityProvider"], "local_research")
            self.assertEqual(identity["identitySubject"], issued.user_id)
            self.assertEqual(identity["roles"], ["guardian"])
            self.assertEqual(identity["guardianChildIds"], [])
            self.assertIsNone(identity["verifiedAt"])
            self.assertNotIn(issued.credential, response.text)
            cookie = response.headers["set-cookie"]
            self.assertIn("HttpOnly", cookie)
            self.assertIn("Secure", cookie)
            self.assertIn("SameSite=strict", cookie)
            saved = tuple(client.cookies.items())
        with self.client() as restored:
            for name, value in saved:
                restored.cookies.set(name, value)
            response = restored.get("/api/v1/me")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["data"]["userId"], issued.user_id)
            self.assertEqual(response.headers["cache-control"], "no-store")

    def test_existing_identity_indexes_migrate_external_verification_time(self) -> None:
        user_id = "521cee56-f054-406b-96b3-bfd4931023bd"
        with connect(self.settings) as connection:
            connection.executescript(
                "CREATE TABLE identity_users (user_id TEXT PRIMARY KEY,display_name TEXT NOT NULL,status TEXT NOT NULL,"
                "created_at REAL NOT NULL,identity_provider TEXT NOT NULL,identity_subject TEXT NOT NULL);"
                "CREATE UNIQUE INDEX identity_provider_subject ON identity_users(identity_provider,identity_subject);"
            )
            connection.execute(
                "INSERT INTO identity_users VALUES (?,?,'active',?,'controlled-provider','controlled-subject')",
                (user_id, "外部核验测试账号", self.now.timestamp()),
            )
        credential = issue_credential(self.settings, user_id, clock=lambda: self.now)
        with self.client() as client:
            login = client.post("/api/v1/session/login", json={"credential": credential.credential})
            self.assertEqual(login.status_code, 200, login.text)
            self.assertIsNone(login.json()["data"]["verifiedAt"])
            with connect(self.settings) as connection:
                connection.execute(
                    "UPDATE identity_users SET verified_at=? WHERE user_id=?",
                    ((self.now - timedelta(hours=1)).timestamp(), user_id),
                )
            identity = client.get("/api/v1/me")
            self.assertEqual(identity.status_code, 200, identity.text)
            self.assertEqual(identity.json()["data"]["identitySubject"], "controlled-subject")
            self.assertEqual(identity.json()["data"]["verifiedAt"], "2026-11-30T07:00:00Z")

    def test_login_cannot_assign_a_role_or_echo_the_credential(self) -> None:
        issued = provision_identity(self.settings, "权限测试", (Role.GUARDIAN,), clock=lambda: self.now)
        with self.client() as client:
            response = client.post("/api/v1/session/login", json={"credential": issued.credential, "roles": ["admin"]})
            self.assertEqual(response.status_code, 422)
            self.assertEqual(response.json()["error"]["code"], "VALIDATION_FAILED")
            self.assertNotIn(issued.credential, response.text)
            response = client.post("/api/v1/session/login", json={"credential": issued.credential})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["data"]["roles"], ["guardian"])
            self.assertNotIn("operations.workspace", response.json()["data"]["capabilities"])

    def test_logout_revokes_the_server_session(self) -> None:
        issued = provision_identity(self.settings, "退出测试", (Role.GUARDIAN,), clock=lambda: self.now)
        with self.client() as client:
            login = client.post("/api/v1/session/login", json={"credential": issued.credential}).json()
            saved = tuple(client.cookies.items())
            response = client.post(
                "/api/v1/session/logout",
                json={"sessionId": login["meta"]["sessionId"]},
                headers={"X-CSRF-Token": login["meta"]["csrfToken"]},
            )
            self.assertEqual(response.status_code, 204)
            for name, value in saved:
                client.cookies.set(name, value)
            response = client.get("/api/v1/me")
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.json()["error"]["code"], "SESSION_EXPIRED")

    def test_repeated_invalid_exchanges_are_rate_limited(self) -> None:
        with self.client() as client:
            for _ in range(self.settings.login_attempts_per_minute):
                response = client.post("/api/v1/session/login", json={"credential": "x" * 43})
                self.assertEqual(response.status_code, 401)
            response = client.post("/api/v1/session/login", json={"credential": "x" * 43})
            self.assertEqual(response.status_code, 429)
            self.assertEqual(response.json()["error"]["code"], "RATE_LIMITED")
            self.assertGreater(int(response.headers["Retry-After"]), 0)

    def test_expired_credential_cannot_establish_a_session(self) -> None:
        credential = self.issue()
        self.now += timedelta(seconds=self.settings.credential_ttl_seconds + 1)
        with self.client() as client:
            response = client.post("/api/v1/session/login", json={"credential": credential})
            self.assertEqual(response.status_code, 401)
            self.assertEqual(client.get("/api/v1/me").status_code, 401)

    def test_expired_server_session_is_rejected(self) -> None:
        credential = self.issue()
        with self.client() as client:
            response = client.post("/api/v1/session/login", json={"credential": credential})
            self.assertEqual(response.status_code, 200)
            self.now += timedelta(seconds=self.settings.session_ttl_seconds + 1)
            response = client.get("/api/v1/me")
            self.assertEqual(response.status_code, 401)

    def test_credential_replay_does_not_create_a_second_session(self) -> None:
        credential = self.issue()
        with self.client() as first:
            response = first.post("/api/v1/session/login", json={"credential": credential})
            self.assertEqual(response.status_code, 200)
        with self.client() as second:
            response = second.post("/api/v1/session/login", json={"credential": credential})
            self.assertEqual(response.status_code, 401)
            self.assertEqual(second.get("/api/v1/me").status_code, 401)

    def test_cross_origin_exchange_does_not_consume_the_credential(self) -> None:
        credential = self.issue()
        with self.client() as client:
            response = client.post(
                "/api/v1/session/login", json={"credential": credential}, headers={"Origin": "https://other.test"}
            )
            self.assertEqual(response.status_code, 403)
            response = client.post(
                "/api/v1/session/login", json={"credential": credential}, headers={"Origin": "https://testserver"}
            )
            self.assertEqual(response.status_code, 200)

    def test_logout_requires_the_matching_session_and_csrf_token(self) -> None:
        with self.client() as client:
            login = client.post("/api/v1/session/login", json={"credential": self.issue()}).json()
            target = {"sessionId": login["meta"]["sessionId"]}
            self.assertEqual(client.post("/api/v1/session/logout", json=target).status_code, 403)
            self.assertEqual(client.get("/api/v1/me").status_code, 200)
            response = client.post(
                "/api/v1/session/logout",
                json={"sessionId": "other-session"},
                headers={"X-CSRF-Token": login["meta"]["csrfToken"]},
            )
            self.assertEqual(response.status_code, 403)
            response = client.post(
                "/api/v1/session/logout",
                json=target,
                headers={"X-CSRF-Token": login["meta"]["csrfToken"], "Origin": "https://other.test"},
            )
            self.assertEqual(response.status_code, 403)
            self.assertEqual(client.get("/api/v1/me").status_code, 200)

    def test_invalid_input_does_not_echo_secrets(self) -> None:
        secret = "sensitive credential that is not valid"
        with self.client() as client:
            response = client.post("/api/v1/session/login", json={"credential": secret})
            self.assertEqual(response.status_code, 422)
            self.assertEqual(response.json()["error"]["code"], "VALIDATION_FAILED")
            self.assertNotIn(secret, response.text)

    def test_concurrent_exchange_consumes_the_credential_once(self) -> None:
        credential = self.issue()

        def exchange() -> int:
            with self.client() as client:
                return int(client.post("/api/v1/session/login", json={"credential": credential}).status_code)

        with ThreadPoolExecutor(max_workers=2) as executor:
            statuses = sorted(executor.map(lambda _: exchange(), range(2)))
        self.assertEqual(statuses, [200, 401])

    def test_secure_mode_does_not_exchange_credentials_over_plain_http(self) -> None:
        credential = self.issue()
        app = create_app(self.service, product_settings=self.settings, product_clock=lambda: self.now)
        with TestClient(app, base_url="http://testserver") as client:
            response = client.post("/api/v1/session/login", json={"credential": credential})
            self.assertEqual(response.status_code, 503)
        with self.client() as secure:
            response = secure.post("/api/v1/session/login", json={"credential": credential})
            self.assertEqual(response.status_code, 200)

    def test_secure_session_cannot_be_read_over_plain_http(self) -> None:
        with self.client() as secure:
            response = secure.post("/api/v1/session/login", json={"credential": self.issue()})
            self.assertEqual(response.status_code, 200)
            token = secure.cookies.get(self.settings.cookie_name)
        app = create_app(self.service, product_settings=self.settings, product_clock=lambda: self.now)
        with TestClient(app, base_url="http://testserver") as plain:
            response = plain.get("/api/v1/me", headers={"Cookie": f"{self.settings.cookie_name}={token}"})
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("data", response.json())

    def test_new_credential_returns_to_the_same_existing_identity(self) -> None:
        first = provision_identity(self.settings, "长期账号", (Role.GUARDIAN,), clock=lambda: self.now)
        second = issue_credential(self.settings, first.user_id, clock=lambda: self.now)
        self.assertEqual(second.user_id, first.user_id)
        self.assertNotEqual(second.credential, first.credential)
        with self.client() as client:
            response = client.post("/api/v1/session/login", json={"credential": second.credential})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["data"]["userId"], first.user_id)
            self.assertEqual(response.json()["data"]["roles"], ["guardian"])

    def test_display_name_is_normalized_before_becoming_identity_data(self) -> None:
        issued = provision_identity(self.settings, " e\u0301 ", (Role.GUARDIAN,), clock=lambda: self.now)
        with self.client() as client:
            response = client.post("/api/v1/session/login", json={"credential": issued.credential})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["displayName"], "é")
