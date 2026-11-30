import io
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from fastapi.openapi.models import OpenAPI
from fastapi.testclient import TestClient

from shenban.api.app import create_app
from shenban.api.models import ModelChoice, Recognition
from shenban.api.service import SpeechService
from shenban.asr.contracts import ASRResponse


def wav_bytes() -> bytes:
    stream = io.BytesIO()
    with wave.open(stream, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(b"\x01\x00" * 1600)
    return stream.getvalue()


class FixedRecognizer:
    def recognize(self, path: Path, model: ModelChoice) -> Recognition:
        return Recognition(text="我要喝水", model_version=f"fixture-{model}")


class WebTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.dist = self.root / "frontend" / "dist"
        self.service = SpeechService(FixedRecognizer(), self.root / "requests")

    def client(self) -> TestClient:
        return TestClient(create_app(self.service, frontend_dist=self.dist))

    def build(self) -> None:
        (self.dist / "assets").mkdir(parents=True)
        (self.dist / "index.html").write_text('<!doctype html><html lang="zh-CN"><body>表达界面</body></html>')
        (self.dist / "account.html").write_text('<!doctype html><html lang="zh-CN"><body>账号界面</body></html>')
        (self.dist / "assets" / "app.js").write_text('document.title = "声伴";')

    def test_three_pages_serve_the_same_build_and_research_remains_available(self) -> None:
        self.build()
        with self.client() as client:
            for path in ("/", "/review", "/show"):
                with self.subTest(path=path):
                    response = client.get(path)
                    self.assertEqual(response.status_code, 200)
                    self.assertIn("text/html", response.headers["content-type"])
                    self.assertEqual(response.text, '<!doctype html><html lang="zh-CN"><body>表达界面</body></html>')
            research = client.get("/research")
        self.assertEqual(research.status_code, 200)
        self.assertIn("上传一段自己的录音", research.text)

    def test_missing_build_preserves_the_research_page(self) -> None:
        with self.client() as client:
            for path in ("/", "/review", "/show", "/research"):
                with self.subTest(path=path):
                    response = client.get(path)
                    self.assertEqual(response.status_code, 200)
                    self.assertIn("上传一段自己的录音", response.text)
            self.assertEqual(client.get("/assets/missing.js").status_code, 404)
            self.assertEqual(client.get("/account").status_code, 503)

    def test_account_build_is_available_without_caching_identity_content(self) -> None:
        self.build()
        with self.client() as client:
            response = client.get("/account")
        self.assertEqual(response.status_code, 200)
        self.assertIn("账号界面", response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_only_build_assets_are_public(self) -> None:
        self.build()
        for name in ("models", "data", "docs"):
            directory = self.root / name
            directory.mkdir()
            (directory / "private.txt").write_text("private")
        (self.dist / "private.txt").write_text("private")
        (self.dist / "assets" / "outside.txt").symlink_to(self.root / "data" / "private.txt")
        with self.client() as client:
            response = client.get("/assets/app.js")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.text, 'document.title = "声伴";')
            for path in (
                "/models/private.txt",
                "/data/private.txt",
                "/docs/private.txt",
                "/frontend/dist/private.txt",
                "/private.txt",
                "/assets/private.txt",
                "/assets/outside.txt",
                "/assets/%2e%2e/private.txt",
                "/unknown",
            ):
                with self.subTest(path=path):
                    self.assertEqual(client.get(path).status_code, 404)

    def test_example_download_returns_only_the_fixed_audio(self) -> None:
        payload = wav_bytes()
        with patch("shenban.api.app.example_audio", return_value=payload), self.client() as client:
            response = client.get("/demo/example.wav?sample_id=other&path=models/private.wav")
            other = client.get("/demo/other.wav")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "audio/wav")
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.content, payload)
        self.assertEqual(other.status_code, 404)

    def test_unavailable_example_returns_a_retryable_error(self) -> None:
        for failure in (OSError("private/location"), ValueError("private/location"), StopIteration()):
            with self.subTest(failure=type(failure).__name__):
                with patch("shenban.api.app.example_audio", side_effect=failure), self.client() as client:
                    response = client.get("/demo/example.wav")
                self.assertEqual(response.status_code, 503)
                self.assertIn("本机研究示例不可用", response.text)
                self.assertNotIn("private/location", response.text)

    def test_existing_demo_endpoints_health_and_openapi_remain_available(self) -> None:
        self.build()
        payload = wav_bytes()
        with patch("shenban.api.app.example_audio", return_value=payload), self.client() as client:
            for path in ("/demo/example", "/demo/transcribe"):
                with self.subTest(path=path):
                    response = (
                        client.post(path)
                        if path == "/demo/example"
                        else client.post(path, files={"audio": ("sample.wav", payload, "audio/wav")})
                    )
                    self.assertEqual(response.status_code, 200)
                    self.assertIn("待核对", response.text)
                    self.assertIn("我要喝水", response.text)
            self.assertEqual(client.get("/health").status_code, 200)
            schema = OpenAPI.model_validate_json(client.get("/openapi.json").text)
            response = client.post(
                "/v1/asr/dysarthria/transcribe", files={"audio": ("sample.wav", payload, "audio/wav")}
            )
        paths = set(schema.paths or ())
        self.assertIn("/v1/asr/dysarthria/transcribe", paths)
        self.assertTrue(all(path == "/v1/asr/dysarthria/transcribe" or path.startswith("/api/v1/") for path in paths))
        self.assertNotIn("/research", paths)
        result = ASRResponse.model_validate_json(response.text)
        self.assertEqual(result.transcript_candidates[0].text, "我要喝水")
        self.assertEqual(result.decision, "needs_confirmation")
