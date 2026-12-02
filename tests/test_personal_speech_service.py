import io
import tempfile
import unittest
import wave
from pathlib import Path

from shenban.api.models import ModelChoice, Recognition
from shenban.api.service import SpeechService
from shenban.asr.config import ModelConfig
from shenban.asr.personal.inference import PersonalInferenceTarget


def wav_bytes(signal: bytes = b"\x01\x00" * 1600) -> bytes:
    stream = io.BytesIO()
    with wave.open(stream, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(signal)
    return stream.getvalue()


class SharedRecognizer:
    def recognize(self, path: Path, model: ModelChoice) -> Recognition:
        return Recognition(text="共用识别", model_version=f"fixture-{model}")


class ProfileRecognizer(SharedRecognizer):
    def recognize_personal(self, path: Path, target: PersonalInferenceTarget) -> Recognition:
        if target.adapter_directory.name == "missing":
            raise FileNotFoundError(target.adapter_directory)
        text = " 我要喝水 " if target.adapter_directory.name == "first" else " 我想休息 "
        return Recognition(text=text, model_version=target.model_version)


class PersonalSpeechServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def target(self, adapter_name: str, model_version: str) -> PersonalInferenceTarget:
        return PersonalInferenceTarget(
            model=ModelConfig(revision="0" * 40),
            adapter_directory=self.root / adapter_name,
            device="cpu",
            model_version=model_version,
        )

    def test_successive_personal_requests_use_their_own_adapter_and_version(self) -> None:
        service = SpeechService(ProfileRecognizer(), self.root)
        self.assertTrue(service.supports_personal)

        first = service.transcribe_personal(wav_bytes(), self.target("first", "profile-first"))
        second = service.transcribe_personal(wav_bytes(), self.target("second", "profile-second"))

        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.response.decision, "needs_confirmation")
        self.assertEqual(first.response.model_version, "profile-first")
        self.assertEqual(first.response.transcript_candidates[0].text, "我要喝水")
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.response.model_version, "profile-second")
        self.assertEqual(second.response.transcript_candidates[0].text, "我想休息")

    def test_shared_recognizer_without_personal_capability_keeps_its_default(self) -> None:
        service = SpeechService(SharedRecognizer(), self.root)
        self.assertFalse(service.supports_personal)

        unavailable = service.transcribe_personal(wav_bytes(), self.target("first", "profile-first"))
        self.assertEqual(unavailable.status_code, 503)
        self.assertEqual(unavailable.response.transcript_candidates, ())

        shared = service.transcribe(wav_bytes())
        self.assertEqual(shared.status_code, 200)
        self.assertEqual(shared.response.model_version, "fixture-adapted")
        self.assertEqual(shared.response.transcript_candidates[0].text, "共用识别")

    def test_personal_requests_reject_invalid_and_silent_audio(self) -> None:
        service = SpeechService(ProfileRecognizer(), self.root)
        target = self.target("first", "profile-first")

        for payload, status in ((b"invalid audio", 400), (wav_bytes(b"\0" * 3200), 200)):
            with self.subTest(status=status):
                result = service.transcribe_personal(payload, target)
                self.assertEqual(result.status_code, status)
                self.assertEqual(result.response.decision, "unavailable")
                self.assertEqual(result.response.transcript_candidates, ())

    def test_unavailable_personal_weights_do_not_use_the_shared_model(self) -> None:
        service = SpeechService(ProfileRecognizer(), self.root)
        result = service.transcribe_personal(wav_bytes(), self.target("missing", "profile-missing"))

        self.assertEqual(result.status_code, 503)
        self.assertEqual(result.response.decision, "unavailable")
        self.assertEqual(result.response.transcript_candidates, ())
