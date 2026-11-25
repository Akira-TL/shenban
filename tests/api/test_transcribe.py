import io
import tempfile
import unittest
import wave
from pathlib import Path

from fastapi.testclient import TestClient

from shenban.api.app import create_app
from shenban.api.models import ModelChoice, Recognition
from shenban.api.service import SpeechService
from shenban.asr.contracts import ASRResponse


def wav_bytes(signal: bytes = b"\x01\x00" * 1600) -> bytes:
    stream = io.BytesIO()
    with wave.open(stream, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(signal)
    return stream.getvalue()


class FixedRecognizer:
    def recognize(self, path: Path, model: ModelChoice) -> Recognition:
        return Recognition(text="我要喝水", model_version=f"fixture-{model}")


class UnavailableRecognizer:
    def recognize(self, path: Path, model: ModelChoice) -> Recognition:
        raise RuntimeError("model unavailable")


class EmptyRecognizer:
    def recognize(self, path: Path, model: ModelChoice) -> Recognition:
        return Recognition(text="   ", model_version="fixture")


class TranscriptionAPITests(unittest.TestCase):
    def test_recognized_text_remains_unconfirmed_without_fabricated_confidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client = TestClient(create_app(SpeechService(FixedRecognizer(), Path(directory))))
            response = client.post(
                "/v1/asr/dysarthria/transcribe",
                files={"audio": ("sample.wav", wav_bytes(), "audio/wav")},
            )
        self.assertEqual(response.status_code, 200)
        result = ASRResponse.model_validate_json(response.text)
        self.assertEqual(result.transcript_candidates[0].text, "我要喝水")
        self.assertEqual(result.decision, "needs_confirmation")
        self.assertEqual(result.score_type, "unavailable")
        self.assertIsNone(result.transcript_candidates[0].score)
        self.assertEqual(result.speech_segments, ())

    def test_invalid_audio_returns_an_unavailable_result(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client = TestClient(create_app(SpeechService(FixedRecognizer(), Path(directory))))
            response = client.post(
                "/v1/asr/dysarthria/transcribe", files={"audio": ("invalid.wav", b"invalid audio", "audio/wav")}
            )
        self.assertEqual(response.status_code, 400)
        result = ASRResponse.model_validate_json(response.text)
        self.assertEqual(result.decision, "unavailable")
        self.assertEqual(result.transcript_candidates, ())

    def test_digital_silence_does_not_produce_a_guessed_utterance(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client = TestClient(create_app(SpeechService(FixedRecognizer(), Path(directory))))
            response = client.post(
                "/v1/asr/dysarthria/transcribe", files={"audio": ("silence.wav", wav_bytes(b"\0" * 3200), "audio/wav")}
            )
        self.assertEqual(response.status_code, 200)
        result = ASRResponse.model_validate_json(response.text)
        self.assertEqual(result.decision, "unavailable")
        self.assertEqual(result.transcript_candidates, ())

    def test_model_failure_returns_a_retryable_unavailable_result(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client = TestClient(create_app(SpeechService(UnavailableRecognizer(), Path(directory))))
            response = client.post(
                "/v1/asr/dysarthria/transcribe", files={"audio": ("sample.wav", wav_bytes(), "audio/wav")}
            )
        self.assertEqual(response.status_code, 503)
        result = ASRResponse.model_validate_json(response.text)
        self.assertEqual(result.decision, "unavailable")
        self.assertIsNotNone(result.failure_reason)

    def test_empty_model_output_is_not_a_confirmation_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client = TestClient(create_app(SpeechService(EmptyRecognizer(), Path(directory))))
            response = client.post(
                "/v1/asr/dysarthria/transcribe", files={"audio": ("sample.wav", wav_bytes(), "audio/wav")}
            )
        result = ASRResponse.model_validate_json(response.text)
        self.assertEqual(result.decision, "unavailable")
        self.assertEqual(result.transcript_candidates, ())

    def test_demo_upload_rejection_remains_a_readable_page(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            client = TestClient(create_app(SpeechService(FixedRecognizer(), Path(directory))))
            response = client.post("/demo/transcribe", files={"audio": ("large.wav", b"\0" * 1_100_001)})
        self.assertEqual(response.status_code, 413)
        self.assertIn("text/html", response.headers["content-type"])
        self.assertIn("录音", response.text)
