import io
import struct
import unittest
import wave

from shenban.audio import inspect_audio


def wav_bytes(samples: tuple[int, ...], rate: int = 4, channels: int = 1) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(channels)
        audio.setsampwidth(2)
        audio.setframerate(rate)
        audio.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return output.getvalue()


class AudioAuditTests(unittest.TestCase):
    def test_reads_duration_and_detects_clipping_from_known_pcm(self) -> None:
        result = inspect_audio(wav_bytes((0, 0, 0, 0, 32767, -32768, 16384, -16384)))
        self.assertEqual(result.frames, 8)
        self.assertEqual(result.duration_seconds, 2.0)
        self.assertEqual(result.zero_sample_ratio, 0.5)
        self.assertEqual(result.clipped_sample_ratio, 0.25)

    def test_truncated_pcm_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            inspect_audio(wav_bytes((100, -100, 100, -100))[:-2])

    def test_all_zero_audio_is_measured_without_infinite_values(self) -> None:
        result = inspect_audio(wav_bytes((0, 0, 0, 0)))
        self.assertIsNone(result.rms_dbfs)
        self.assertEqual(result.zero_sample_ratio, 1.0)
        self.assertEqual(result.low_energy_frame_ratio, 1.0)
