import struct
from math import log10

import numpy as np
from numpy.typing import NDArray

from shenban.product.collections.sample_quality.models import (
    CheckResult,
    QualityChecks,
    QualityMetrics,
    QualityPolicy,
    QualityReport,
)
from shenban.product.errors import ProductError

RIFF_HEADER = struct.Struct("<4sI4s")
CHUNK_HEADER = struct.Struct("<4sI")
PCM_FORMAT = struct.Struct("<HHIIHH")
EXTENSIBLE_FORMAT = struct.Struct("<HHI16s")
PCM_SUBTYPE = bytes.fromhex("0100000000001000800000aa00389b71")
FULL_SCALE = 32768
NOISE_WINDOW_MS = 20
LOW_ENERGY_QUANTILE_DIVISOR = 5
MIN_NOISE_WINDOWS = 3


def _invalid_wav() -> ProductError:
    return ProductError(415, "MEDIA_UNSUPPORTED", "录音须为完整的单声道 16 位 PCM WAV")


def _is_pcm16(encoding: int, chunk: memoryview) -> bool:
    extension = chunk[PCM_FORMAT.size :]
    if encoding == 1:
        return not extension or (len(extension) == 2 and extension.tobytes() == b"\x00\x00")
    if encoding != 0xFFFE or len(extension) != EXTENSIBLE_FORMAT.size:
        return False
    values: tuple[int, int, int, bytes] = EXTENSIBLE_FORMAT.unpack(extension)
    size, valid_bits, channel_mask, subtype = values
    return size == 22 and valid_bits == 16 and channel_mask.bit_count() <= 1 and subtype == PCM_SUBTYPE


def _pcm_frames(payload: bytes) -> tuple[int, memoryview]:
    if len(payload) < RIFF_HEADER.size:
        raise _invalid_wav()
    container, size, form = RIFF_HEADER.unpack_from(payload)
    if container != b"RIFF" or form != b"WAVE" or size + 8 != len(payload):
        raise _invalid_wav()
    data = memoryview(payload)
    sample_rate = 0
    frames: memoryview | None = None
    offset = RIFF_HEADER.size
    while offset < len(data):
        start = offset + CHUNK_HEADER.size
        if start > len(data):
            raise _invalid_wav()
        name, size = CHUNK_HEADER.unpack_from(data, offset)
        end = start + size
        offset = end + size % 2
        if offset > len(data):
            raise _invalid_wav()
        if name == b"fmt ":
            if sample_rate or size < PCM_FORMAT.size:
                raise _invalid_wav()
            encoding, channels, sample_rate, byte_rate, frame_size, bits = PCM_FORMAT.unpack_from(data, start)
            if (channels, frame_size, bits) != (1, 2, 16) or not sample_rate or byte_rate != sample_rate * frame_size:
                raise _invalid_wav()
            if not _is_pcm16(encoding, data[start:end]):
                raise _invalid_wav()
        elif name == b"data":
            if not sample_rate or frames is not None or size % 2:
                raise _invalid_wav()
            frames = data[start:end]
    if frames is None:
        raise _invalid_wav()
    return sample_rate, frames


def _power_dbfs(power: float) -> float | None:
    return 10 * log10(power / FULL_SCALE**2) if power > 0 else None


def _background_power(powers: NDArray[np.float64], sample_rate: int) -> float | None:
    window_size = max(1, sample_rate * NOISE_WINDOW_MS // 1000)
    windows = powers.size // window_size
    low_windows = windows // LOW_ENERGY_QUANTILE_DIVISOR
    if low_windows < MIN_NOISE_WINDOWS:
        return None
    window_powers = powers[: windows * window_size].reshape(windows, window_size).mean(axis=1)
    return float(np.partition(window_powers, low_windows - 1)[:low_windows].mean())


def _volume_failures(metrics: QualityMetrics, policy: QualityPolicy) -> tuple[str, ...]:
    if metrics.rms_dbfs is None:
        return ("NO_AUDIO",) if metrics.clipped_fraction is None else ("SILENCE",)
    failures = []
    if metrics.rms_dbfs < policy.min_rms_dbfs:
        failures.append("VOLUME_TOO_LOW")
    if metrics.peak_dbfs is not None and metrics.peak_dbfs > policy.max_peak_dbfs:
        failures.append("PEAK_TOO_HIGH")
    if metrics.clipped_fraction is not None and metrics.clipped_fraction > policy.max_clipped_fraction:
        failures.append("CLIPPING_EXCESSIVE")
    return tuple(failures)


def _duration_failure(frames: int, policy: QualityPolicy) -> str | None:
    if frames * 1000 < policy.min_duration_ms * policy.sample_rate:
        return "DURATION_TOO_SHORT"
    if frames * 1000 > policy.max_duration_ms * policy.sample_rate:
        return "DURATION_TOO_LONG"
    return None


def assess_recording(payload: bytes, policy: QualityPolicy) -> QualityReport:
    sample_rate, frames = _pcm_frames(payload)
    if sample_rate != policy.sample_rate:
        raise ProductError(415, "MEDIA_UNSUPPORTED", "录音采样率与获准的质量政策不一致")
    samples = np.frombuffer(frames, dtype="<i2")
    frame_count = samples.size
    rms, peak, background, clipped = None, None, None, None
    if frame_count:
        powers = np.square(samples, dtype=np.float64)
        rms = _power_dbfs(float(powers.mean()))
        peak = _power_dbfs(max(-int(samples.min()), int(samples.max())) ** 2)
        background = _background_power(powers, sample_rate)
        clipped = (np.count_nonzero(samples == -FULL_SCALE) + np.count_nonzero(samples == FULL_SCALE - 1)) / frame_count
    metrics = QualityMetrics(
        duration_ms=(frame_count * 2000 + sample_rate) // (2 * sample_rate),
        sample_rate=sample_rate,
        rms_dbfs=rms,
        peak_dbfs=peak,
        noise_floor_dbfs=_power_dbfs(background) if background is not None else None,
        clipped_fraction=clipped,
    )
    volume_failures = _volume_failures(metrics, policy)
    volume: CheckResult = "unknown" if frame_count == 0 else "fail" if volume_failures else "pass"
    noise: CheckResult = "pass"
    noise_failure = None
    if background is None:
        noise_failure, noise = "BACKGROUND_NOISE_UNKNOWN", "unknown"
    elif metrics.noise_floor_dbfs is not None and metrics.noise_floor_dbfs > policy.max_noise_floor_dbfs:
        noise_failure, noise = "BACKGROUND_NOISE_HIGH", "fail"
    duration_failure = _duration_failure(frame_count, policy)
    reasons = volume_failures + tuple(reason for reason in (noise_failure, duration_failure) if reason is not None)
    return QualityReport(
        status="rejected" if reasons else "accepted",
        algorithm_version=policy.algorithm_version,
        reasons=reasons,
        checks=QualityChecks(volume=volume, noise=noise, duration="fail" if duration_failure else "pass"),
        metrics=metrics,
    )
