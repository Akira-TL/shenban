import io
import math
import wave

import numpy as np
from numpy.typing import NDArray

from shenban.records import AudioStats


def inspect_audio(payload: bytes) -> AudioStats:
    with wave.open(io.BytesIO(payload), "rb") as audio:
        rate = audio.getframerate()
        channels = audio.getnchannels()
        width = audio.getsampwidth()
        frames = audio.getnframes()
        if width != 2 or audio.getcomptype() != "NONE":
            raise ValueError("审计器仅接受未压缩的 16 位 PCM")
        data = audio.readframes(frames)
        if not frames or len(data) != frames * channels * width:
            raise ValueError("音频为空或帧数据不完整")
    samples: NDArray[np.int16] = np.frombuffer(data, dtype="<i2")
    values = samples.astype(np.float64) / 32768.0
    rms = float(np.sqrt(np.mean(values * values)))
    window = max(1, round(rate * 0.02)) * channels
    complete = len(values) // window
    quiet = 0
    if complete:
        windows = values[: complete * window].reshape(complete, window)
        quiet = int(np.count_nonzero(np.mean(windows * windows, axis=1) < 0.00001))
    tail = values[complete * window :]
    if len(tail):
        quiet += int(float(np.mean(tail * tail)) < 0.00001)
    return AudioStats(
        sample_rate=rate,
        channels=channels,
        sample_width=width,
        frames=frames,
        duration_seconds=frames / rate,
        rms_dbfs=20 * math.log10(rms) if rms else None,
        peak=float(np.max(np.abs(values))),
        zero_sample_ratio=float(np.count_nonzero(samples == 0) / len(samples)),
        clipped_sample_ratio=float(np.count_nonzero((samples == -32768) | (samples == 32767)) / len(samples)),
        low_energy_frame_ratio=quiet / (complete + bool(len(tail))),
    )
