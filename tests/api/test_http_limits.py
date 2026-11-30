import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from shenban.api.app import create_app
from shenban.api.models import ModelChoice, Recognition
from shenban.api.service import SpeechService
from shenban.product.database import ProductSettings


class NoSpeech:
    def recognize(self, path: Path, model: ModelChoice) -> Recognition:
        raise AssertionError("请求大小错误不得调用语音模型")


class HttpLimitTests(unittest.TestCase):
    def test_product_body_limit_returns_safe_json_with_matching_request_identifier(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = create_app(
                SpeechService(NoSpeech(), root / "audio"),
                product_settings=ProductSettings(database_path=root / "state.sqlite3"),
            )
            with TestClient(app, base_url="https://testserver") as client:
                response = client.post(
                    "/api/v1/session/login", json={"credential": "private-test-value" + "x" * (2 * 1024 * 1024)}
                )
        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.headers["content-type"], "application/json")
        self.assertEqual(response.headers["cache-control"], "no-store")
        body = response.json()["error"]
        self.assertEqual(body["code"], "PAYLOAD_TOO_LARGE")
        self.assertEqual(body["requestId"], response.headers["x-request-id"])
        self.assertNotIn("private-test-value", response.text)
