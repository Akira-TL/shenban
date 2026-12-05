import asyncio
import io
import logging
import os
import signal
import stat
import wave
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from shenban.product.expression_sessions.playback.render import MAX_WAVE_BYTES

ROOT = Path(__file__).resolve().parents[3]
ENGINE = ROOT / "scripts/product/voice-engine/engine.sh"
ENGINE_TIMEOUT = 60
MAX_MODEL_BYTES = 32_000_000
LOG = logging.getLogger(__name__)


class InvalidAudio(ValueError):
    pass


class EngineFailed(RuntimeError):
    pass


@dataclass(frozen=True)
class WaveStats:
    sample_rate: int
    frames: int
    duration_ms: int
    rms: float


def inspect_wave(wav: bytes) -> WaveStats:
    if (
        not 44 < len(wav) <= MAX_WAVE_BYTES
        or wav[:4] != b"RIFF"
        or wav[8:12] != b"WAVE"
        or int.from_bytes(wav[4:8], "little") != len(wav) - 8
    ):
        raise InvalidAudio
    try:
        with wave.open(io.BytesIO(wav), "rb") as reader:
            rate, frames = reader.getframerate(), reader.getnframes()
            if (
                reader.getnchannels() != 1
                or reader.getsampwidth() != 2
                or reader.getcomptype() != "NONE"
                or not 8_000 <= rate <= 96_000
                or not 0 < frames <= (len(wav) - 44) // 2
            ):
                raise InvalidAudio
            pcm = reader.readframes(frames)
            if len(pcm) != frames * 2 or reader.readframes(1):
                raise InvalidAudio
    except (EOFError, wave.Error) as error:
        raise InvalidAudio from error
    duration = (frames * 1000 + rate // 2) // rate
    rms = float(np.frombuffer(pcm, dtype="<i2").std(dtype=np.float64))
    if duration < 100 or rms < 16:
        raise InvalidAudio
    return WaveStats(rate, frames, duration, rms)


def artifact_size(descriptor: int, maximum: int) -> int:
    info = os.fstat(descriptor)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= maximum:
        raise EngineFailed("artifact")
    return info.st_size


def check_model(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        artifact_size(descriptor, MAX_MODEL_BYTES)
    finally:
        os.close(descriptor)


def read_audio(path: Path) -> bytes:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        size = artifact_size(descriptor, MAX_WAVE_BYTES)
        wav = stream.read(size + 1)
        if len(wav) != size:
            raise InvalidAudio
    return wav


async def run_engine(operation: str, *paths: Path, scratch: Path, text: str | None = None) -> None:
    process = await asyncio.create_subprocess_exec(
        "bash",
        str(ENGINE),
        operation,
        *(str(path) for path in paths),
        cwd=ROOT,
        env=os.environ | {"TMPDIR": str(scratch), "SHENBAN_VOICE_ENGINE_TMPDIR": str(scratch)},
        stdin=asyncio.subprocess.DEVNULL if text is None else asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        await asyncio.wait_for(process.communicate(None if text is None else text.encode("utf-8")), ENGINE_TIMEOUT)
    except TimeoutError as error:
        raise EngineFailed("timeout") from error
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            stopper = await asyncio.create_subprocess_exec(
                "pkill",
                "--signal",
                "KILL",
                "--session",
                str(process.pid),
                ".",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await stopper.wait()
            await process.wait()
    if process.returncode:
        LOG.warning("合成引擎退出 operation=%s code=%s", operation, process.returncode)
        raise EngineFailed("exit")
