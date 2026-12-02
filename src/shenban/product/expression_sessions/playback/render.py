import io
import shutil
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from shenban.product.errors import ProductError

VOICE_ID = UUID("ff3b1d20-e351-49f8-b3fc-302a91840fb1")
VOICE_VERSION = UUID("536b81c1-a3d1-49c2-a973-49aff85478ab")
MAX_WAVE_BYTES = 16_000_000


@dataclass(frozen=True)
class RenderedAudio:
    payload: bytes
    duration_ms: int


def unavailable() -> ProductError:
    return ProductError(503, "VOICE_UNAVAILABLE", "普通话预设当前不可用，已确认文字仍可查看。")


class PresetRenderer:
    def __init__(self, temporary_root: Path) -> None:
        self.temporary_root = temporary_root
        self.executable = shutil.which("espeak-ng")

    def render(self, text: str) -> RenderedAudio:
        binary = self.executable
        if not binary:
            raise unavailable()
        try:
            with TemporaryDirectory(prefix="playback-", dir=self.temporary_root) as directory:
                output = Path(directory) / "speech.wav"
                subprocess.run(
                    [binary, "-v", "cmn", "-s", "145", "-a", "65", "-w", str(output), "--stdin"],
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
                duration_ms = (frames * 1000 + rate - 1) // rate
            return RenderedAudio(payload, duration_ms)
        except (OSError, ValueError, EOFError, subprocess.SubprocessError, wave.Error):
            raise unavailable() from None
