import io
import os
import shutil
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import NAMESPACE_URL, UUID, uuid5

from shenban.product.errors import ProductError
from shenban.product.expression_sessions.playback.models import PresetKey, PresetVoice

VOICE_ID = UUID("ff3b1d20-e351-49f8-b3fc-302a91840fb1")
VOICE_VERSION = UUID("536b81c1-a3d1-49c2-a973-49aff85478ab")
MAX_WAVE_BYTES = 16_000_000


@dataclass(frozen=True)
class MandarinPreset:
    voice_id: UUID
    version_id: UUID
    key: PresetKey
    label: str
    rate: int
    pitch: int | None = None


def variant(key: PresetKey, label: str, rate: int, pitch: int) -> MandarinPreset:
    voice_id = uuid5(NAMESPACE_URL, f"urn:shenban:mandarin-preset:{key}")
    version_id = uuid5(voice_id, f"espeak-ng:cmn:65:{rate}:{pitch}")
    return MandarinPreset(voice_id, version_id, key, label, rate, pitch)


STANDARD = MandarinPreset(VOICE_ID, VOICE_VERSION, "standard", "标准", 145)
PRESETS = (
    STANDARD,
    variant("sunshine", "阳光", 155, 57),
    variant("gentle", "温柔", 128, 45),
    variant("energetic", "活力", 171, 63),
)


def find_preset(voice_id: UUID) -> MandarinPreset | None:
    return next((preset for preset in PRESETS if preset.voice_id == voice_id), None)


@dataclass(frozen=True)
class RenderedAudio:
    payload: bytes
    duration_ms: int


def unavailable() -> ProductError:
    return ProductError(503, "VOICE_UNAVAILABLE", "普通话预设当前不可用，已确认文字仍可查看。")


class PresetRenderer:
    def __init__(self, temporary_root: Path, *, formal_executable: Path | None = None) -> None:
        self.temporary_root = temporary_root
        self.executable = shutil.which("espeak-ng")
        self.formal_executable = formal_executable

    def _executable_for(self, origin: str) -> str | None:
        if origin == "synthetic":
            return self.executable
        path = self.formal_executable
        if origin != "real" or path is None or not path.is_absolute():
            return None
        try:
            resolved = path.resolve(strict=True)
            return str(resolved) if resolved.is_file() and os.access(resolved, os.X_OK) else None
        except (OSError, RuntimeError, ValueError):
            return None

    def available(self, allow_synthetic: bool, origin: str) -> bool:
        if origin == "synthetic" and not allow_synthetic:
            return False
        return bool(self._executable_for(origin))

    def catalog(self, ready: bool) -> tuple[PresetVoice, ...]:
        return tuple(
            PresetVoice(
                voice_id=preset.voice_id,
                version_id=preset.version_id,
                preset_key=preset.key,
                label=preset.label,
                status="ready" if ready else "unavailable",
                enabled=ready,
                disabled_reason=None if ready else "当前工作区未开放本机普通话预设。",
            )
            for preset in PRESETS
        )

    def render(self, text: str, preset: MandarinPreset = STANDARD, *, origin: str = "synthetic") -> RenderedAudio:
        binary = self._executable_for(origin)
        if not binary:
            raise unavailable()
        try:
            with TemporaryDirectory(prefix="playback-", dir=self.temporary_root) as directory:
                output = Path(directory) / "speech.wav"
                arguments = [binary, "-v", "cmn", "-s", str(preset.rate), "-a", "65"]
                if preset.pitch is not None:
                    arguments.extend(("-p", str(preset.pitch)))
                subprocess.run(
                    [*arguments, "-w", str(output), "--stdin"],
                    input=text.encode("utf-8"),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=True,
                    timeout=20,
                )
                with output.open("rb") as stream:
                    payload = stream.read(MAX_WAVE_BYTES + 1)
            if not payload or len(payload) > MAX_WAVE_BYTES:
                raise unavailable()
            with wave.open(io.BytesIO(payload), "rb") as audio:
                frames, rate = audio.getnframes(), audio.getframerate()
                if frames <= 0 or rate <= 0 or audio.getnchannels() != 1 or audio.getsampwidth() != 2:
                    raise unavailable()
                if len(audio.readframes(frames)) != frames * 2:
                    raise unavailable()
                duration_ms = (frames * 1000 + rate - 1) // rate
            return RenderedAudio(payload, duration_ms)
        except (OSError, ValueError, EOFError, subprocess.SubprocessError, wave.Error):
            raise unavailable() from None
