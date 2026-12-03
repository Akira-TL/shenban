import hashlib
import io
import struct
import wave
from dataclasses import dataclass

from shenban.product.errors import ProductError
from shenban.product.recording_uploads.models import ReserveUpload
from shenban.product.recordings.limits import MIN_DURATION_MS, STANDARD_DURATION_MS, duration_limit, pcm_size
from shenban.product.recordings.wave_fixture import synthetic_frames


def canonical_header(frames: int) -> bytes:
    return struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + frames * 2,
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        16000,
        32000,
        2,
        16,
        b"data",
        frames * 2,
    )


def duration_ms(frames: int) -> int:
    return (frames + 8) // 16


def dimensions(request: ReserveUpload) -> int:
    maximum = duration_limit(request.purpose, assessment=request.assessment is not None)
    if request.byte_size > pcm_size(maximum):
        raise ProductError(413, "FILE_TOO_LARGE", f"录音超过当前用途的 {maximum // 1000} 秒上限")
    frames, remainder = divmod(request.byte_size - 44, 2)
    if (
        remainder
        or request.byte_size < pcm_size(MIN_DURATION_MS)
        or duration_ms(frames) != request.expected_duration_ms
    ):
        raise ProductError(422, "VALIDATION_FAILED", "录音大小和预期时长不符，请重新选择录音")
    return frames


def is_fixture(request: ReserveUpload) -> bool:
    if request.byte_size > pcm_size(STANDARD_DURATION_MS):
        return False
    frames = dimensions(request)
    digest = hashlib.sha256(canonical_header(frames))
    digest.update(synthetic_frames(0, frames))
    return digest.hexdigest() == request.sha256


@dataclass(frozen=True)
class DecodedWave:
    byte_size: int
    duration_ms: int
    sha256: str


def decode(payload: bytes, request: ReserveUpload) -> DecodedWave:
    frames = dimensions(request)
    digest = hashlib.sha256(payload).hexdigest()
    if len(payload) != request.byte_size or digest != request.sha256:
        raise ProductError(422, "CHECKSUM_MISMATCH", "录音内容与提交时的摘要或大小不一致")
    try:
        if payload[:44] != canonical_header(frames):
            raise ValueError
        with wave.open(io.BytesIO(payload), "rb") as reader:
            params = reader.getparams()
            if (params.nchannels, params.sampwidth, params.framerate, params.comptype, params.nframes) != (
                1,
                2,
                16000,
                "NONE",
                frames,
            ):
                raise ValueError
            samples = reader.readframes(frames)
            if len(samples) != 2 * frames or reader.readframes(1):
                raise ValueError
            if not any(samples):
                raise ProductError(422, "NO_AUDIO", "这段录音只有静音，请重新录音")
            return DecodedWave(len(payload), duration_ms(len(samples) // params.sampwidth), digest)
    except (wave.Error, EOFError, ValueError, struct.error):
        raise ProductError(415, "MEDIA_UNSUPPORTED", "请使用标准单声道16 kHz、16位PCM WAV录音") from None
