import struct
import unittest
import wave
from io import BytesIO

from shenban.product.collections.sample_quality.signal import assess_recording
from shenban.product.errors import ProductError
from tests.product.collection_sample_quality.support import sample_policy


def wav(frames: bytes, *, sample_rate: int = 16000, channels: int = 1) -> bytes:
    buffer = BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setparams((channels, 2, sample_rate, 0, "NONE", "not compressed"))
        writer.writeframes(frames)
    return buffer.getvalue()


def square_wave(amplitude: int, milliseconds: int) -> bytes:
    cycle = struct.pack("<hh", amplitude, -amplitude)
    return cycle * (milliseconds * 8)


class RecordingQualityTests(unittest.TestCase):
    def test_measured_quiet_background_and_voiced_frames_pass(self) -> None:
        report = assess_recording(wav(square_wave(128, 200) + square_wave(8192, 800)), sample_policy())

        self.assertEqual(report.status, "accepted")
        self.assertEqual(report.algorithm_version, "pcm16-window-rms-v1")
        self.assertEqual(report.reasons, ())
        self.assertEqual(report.checks.model_dump(), {"volume": "pass", "noise": "pass", "duration": "pass"})
        self.assertEqual(report.metrics.duration_ms, 1000)
        self.assertEqual(report.metrics.sample_rate, 16000)
        self.assertEqual(report.metrics.clipped_fraction, 0)
        rms, peak, noise = report.metrics.rms_dbfs, report.metrics.peak_dbfs, report.metrics.noise_floor_dbfs
        assert rms is not None and peak is not None and noise is not None
        self.assertAlmostEqual(rms, -13.0100, places=4)
        self.assertAlmostEqual(peak, -12.0412, places=4)
        self.assertAlmostEqual(noise, -48.1648, places=4)

    def test_silence_has_null_decibel_values_and_fails_volume(self) -> None:
        report = assess_recording(wav(square_wave(0, 1000)), sample_policy())

        self.assertEqual(report.status, "rejected")
        self.assertEqual(report.reasons, ("SILENCE",))
        self.assertEqual(report.checks.volume, "fail")
        self.assertEqual(
            report.metrics.model_dump(mode="json", by_alias=True),
            {
                "durationMs": 1000,
                "sampleRate": 16000,
                "rmsDbfs": None,
                "peakDbfs": None,
                "noiseFloorDbfs": None,
                "clippedFraction": 0.0,
            },
        )

    def test_short_recording_reports_duration_failure_and_unknown_background(self) -> None:
        report = assess_recording(wav(square_wave(8192, 100)), sample_policy())

        self.assertEqual(report.status, "rejected")
        self.assertIn("DURATION_TOO_SHORT", report.reasons)
        self.assertEqual(report.checks.duration, "fail")
        self.assertEqual(report.checks.volume, "pass")
        self.assertEqual(report.checks.noise, "unknown")
        self.assertIsNone(report.metrics.noise_floor_dbfs)
        self.assertEqual(report.metrics.duration_ms, 100)

    def test_unknown_background_prevents_acceptance_when_other_checks_pass(self) -> None:
        policy = sample_policy().model_copy(update={"min_duration_ms": 100})
        report = assess_recording(wav(square_wave(8192, 100)), policy)

        self.assertEqual(report.status, "rejected")
        self.assertEqual(report.reasons, ("BACKGROUND_NOISE_UNKNOWN",))
        self.assertEqual(report.checks.model_dump(), {"volume": "pass", "noise": "unknown", "duration": "pass"})

    def test_elevated_background_fails_with_a_measured_estimate(self) -> None:
        report = assess_recording(wav(square_wave(1024, 200) + square_wave(8192, 800)), sample_policy())

        self.assertEqual(report.status, "rejected")
        self.assertEqual(report.reasons, ("BACKGROUND_NOISE_HIGH",))
        self.assertEqual(report.checks.model_dump(), {"volume": "pass", "noise": "fail", "duration": "pass"})
        noise = report.metrics.noise_floor_dbfs
        assert noise is not None
        self.assertAlmostEqual(noise, -30.1030, places=4)

    def test_full_scale_endpoints_contribute_to_clipping_and_peak(self) -> None:
        full_scale = struct.pack("<hh", -32768, 32767) * 160
        report = assess_recording(wav(square_wave(128, 200) + square_wave(8192, 780) + full_scale), sample_policy())

        self.assertEqual(report.status, "rejected")
        self.assertEqual(report.reasons, ("PEAK_TOO_HIGH", "CLIPPING_EXCESSIVE"))
        self.assertEqual(report.checks.volume, "fail")
        self.assertEqual(report.metrics.peak_dbfs, 0.0)
        self.assertEqual(report.metrics.clipped_fraction, 0.02)

    def test_duration_limits_use_the_actual_frame_count(self) -> None:
        policy = sample_policy()
        almost_long_enough = square_wave(128, 100) + square_wave(8192, 300)[:-2]
        too_long = square_wave(128, 320) + square_wave(8192, 1280)
        for frames, reason in ((almost_long_enough, "DURATION_TOO_SHORT"), (too_long, "DURATION_TOO_LONG")):
            with self.subTest(reason=reason):
                report = assess_recording(wav(frames), policy)
                self.assertEqual(report.status, "rejected")
                self.assertEqual(report.reasons, (reason,))

    def test_empty_pcm_data_has_no_signal_measurements(self) -> None:
        report = assess_recording(wav(b""), sample_policy())

        self.assertEqual(report.status, "rejected")
        self.assertEqual(report.checks.volume, "unknown")
        self.assertEqual(report.checks.noise, "unknown")
        self.assertEqual(report.metrics.duration_ms, 0)
        self.assertIsNone(report.metrics.clipped_fraction)

    def test_bounded_auxiliary_chunks_are_accepted_and_truncated_chunks_are_rejected(self) -> None:
        source = wav(square_wave(128, 200) + square_wave(8192, 800))
        auxiliary = struct.pack("<4sI", b"JUNK", 1) + b"x\x00"
        extended = b"RIFF" + struct.pack("<I", len(source) + len(auxiliary) - 8) + source[8:] + auxiliary
        self.assertEqual(assess_recording(extended, sample_policy()).status, "accepted")

        truncated = b"RIFF" + struct.pack("<I", len(extended) - 9) + extended[8:-1]
        with self.assertRaises(ProductError) as error:
            assess_recording(truncated, sample_policy())
        self.assertEqual(error.exception.code, "MEDIA_UNSUPPORTED")

    def test_illegal_audio_and_wrong_sample_rate_are_safely_rejected(self) -> None:
        frames = square_wave(128, 200) + square_wave(8192, 800)
        valid = wav(frames)
        for payload in (
            b"invalid",
            valid[:-2],
            valid[:28] + b"\x00\x00\x00\x00" + valid[32:],
            wav(frames + b"\x00"),
            wav(frames, channels=2),
            wav(frames, sample_rate=8000),
        ):
            with self.subTest(size=len(payload)):
                with self.assertRaises(ProductError) as error:
                    assess_recording(payload, sample_policy())
                self.assertEqual((error.exception.status, error.exception.code), (415, "MEDIA_UNSUPPORTED"))
