import hashlib
import os
import struct
import wave
from pathlib import Path

from shenban.product.errors import ProductError
from shenban.product.recordings.files import PrivateAudio, open_audio

MAX_INPUT_BYTES = 1048576
BLOCK_FRAMES = 4096
CYCLE = struct.pack("<h", 1200) * 20 + struct.pack("<h", -1200) * 20


def synthetic_frames(offset: int, count: int) -> bytes:
    start = offset % 40 * 2
    return (CYCLE * ((start + count * 2 + 79) // 80))[start : start + count * 2]


def write_synthetic_wave(path: Path, *, duration_ms: int = 1000) -> None:
    if isinstance(duration_ms, bool) or not isinstance(duration_ms, int) or not 100 <= duration_ms <= 30000:
        raise ValueError("合成测试波形时长须为100至30000毫秒")
    audio = open_audio(path.absolute(), create=True)
    complete = False
    try:
        with os.fdopen(os.dup(audio.descriptor), "wb") as output, wave.open(output, "wb") as writer:
            frames = duration_ms * 16
            writer.setparams((1, 2, 16000, frames, "NONE", "not compressed"))
            for offset in range(0, frames, BLOCK_FRAMES):
                writer.writeframesraw(synthetic_frames(offset, min(BLOCK_FRAMES, frames - offset)))
        os.fsync(audio.descriptor)
        complete = True
    finally:
        try:
            if not complete:
                audio.discard()
        finally:
            audio.close()


def normalize_wave(source: PrivateAudio, target: PrivateAudio) -> tuple[int, int, str]:
    if source.validate().st_size > MAX_INPUT_BYTES:
        raise ProductError(422, "VALIDATION_FAILED", "合成测试录音超过1MiB上限")
    try:
        with os.fdopen(os.dup(source.descriptor), "rb") as input_file, wave.open(input_file, "rb") as reader:
            frames = reader.getnframes()
            if (
                reader.getnchannels() != 1
                or reader.getsampwidth() != 2
                or reader.getframerate() != 16000
                or reader.getcomptype() != "NONE"
                or not 1600 <= frames <= 480000
                or frames % 16 != 0
            ):
                raise ValueError
            with os.fdopen(os.dup(target.descriptor), "w+b") as output_file, wave.open(output_file, "wb") as writer:
                writer.setparams((1, 2, 16000, frames, "NONE", "not compressed"))
                offset = 0
                while offset < frames:
                    count = min(BLOCK_FRAMES, frames - offset)
                    block = reader.readframes(count)
                    if block != synthetic_frames(offset, count):
                        raise ValueError
                    writer.writeframesraw(block)
                    offset += count
                if reader.readframes(1):
                    raise ValueError
            os.fsync(target.descriptor)
            os.fsync(target.directory)
            size = target.validate().st_size
            os.lseek(target.descriptor, 0, os.SEEK_SET)
            fingerprint = hashlib.sha256()
            while block := os.read(target.descriptor, 65536):
                fingerprint.update(block)
            return frames // 16, size, fingerprint.hexdigest()
    except (wave.Error, EOFError, ValueError, struct.error, OverflowError):
        raise ProductError(
            422, "VALIDATION_FAILED", "仅接受100毫秒至30秒、单声道16kHz PCM16的指定合成方波WAV"
        ) from None
