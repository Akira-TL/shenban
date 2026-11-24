import struct
import unittest

from test_audio import wav_bytes

from shenban.preparation import prepare_audio


class AudioPreparationTests(unittest.TestCase):
    def test_repairs_only_the_declared_length_and_preserves_available_frames(self) -> None:
        payload = bytearray(wav_bytes((100, -100, 200, -200), channels=2))
        struct.pack_into("<I", payload, 40, len(payload))
        prepared = prepare_audio(bytes(payload), repair_header=True)
        self.assertTrue(prepared.header_repaired)
        self.assertEqual(prepared.original_channels, 2)
        self.assertEqual(len(prepared.signal), 2)
        self.assertEqual(prepared.signal.tolist(), [0.0, 0.0])

    def test_known_length_error_requires_explicit_repair(self) -> None:
        payload = bytearray(wav_bytes((100, 100, -100, -100), channels=2))
        struct.pack_into("<I", payload, 40, len(payload))
        with self.assertRaises(ValueError):
            prepare_audio(bytes(payload))

    def test_arbitrary_truncation_is_not_silently_repaired(self) -> None:
        with self.assertRaises(ValueError):
            prepare_audio(wav_bytes((100, -100, 200, -200), channels=2)[:-4], repair_header=True)
