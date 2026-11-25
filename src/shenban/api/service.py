import tempfile
import time
import wave
from pathlib import Path
from threading import Lock

from shenban.api.audio import validate_audio
from shenban.api.models import ModelChoice, Recognizer, ServiceResult
from shenban.asr.contracts import ASRResponse, Candidate


def unavailable(reason: str, status_code: int, started: float, model_version: str = "unavailable") -> ServiceResult:
    return ServiceResult(
        status_code=status_code,
        response=ASRResponse(
            model_version=model_version,
            decision="unavailable",
            failure_reason=reason,
            latency_ms=(time.perf_counter() - started) * 1000,
        ),
    )


class SpeechService:
    def __init__(self, recognizer: Recognizer, temporary_root: Path) -> None:
        self.recognizer = recognizer
        self.temporary_root = temporary_root
        self.temporary_root.mkdir(parents=True, exist_ok=True)
        self.lock = Lock()

    def transcribe(self, payload: bytes, model: ModelChoice = "adapted") -> ServiceResult:
        started = time.perf_counter()
        try:
            audio = validate_audio(payload)
        except (ValueError, EOFError, wave.Error):
            return unavailable("无法读取录音，请选择不超过30秒、16 kHz单声道16位PCM格式的WAV文件", 400, started)
        if not audio.signal.any():
            return unavailable("录音为数字静音，没有可供识别的声音，请重新录制", 200, started)
        try:
            with self.lock, tempfile.TemporaryDirectory(dir=self.temporary_root) as directory:
                path = Path(directory) / "input.wav"
                path.write_bytes(payload)
                result = self.recognizer.recognize(path, model)
        except (OSError, RuntimeError, ValueError, ImportError):
            return unavailable("识别模型或本机资源暂时不可用，请稍后重试", 503, started)
        if not result.text.strip():
            return unavailable(
                "本次未得到可核对的识别文字，请重新录制或使用其他输入方式", 200, started, result.model_version
            )
        return ServiceResult(
            status_code=200,
            response=ASRResponse(
                model_version=result.model_version,
                transcript_candidates=(Candidate(text=result.text.strip()),),
                latency_ms=(time.perf_counter() - started) * 1000,
            ),
        )
