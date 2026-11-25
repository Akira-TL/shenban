import unittest

from shenban.asr.baseline import Prediction
from shenban.asr.evaluation.comparison import pair_predictions
from shenban.asr.metrics import CharacterScore


def row(sample: str, speaker: str, reference: str, prediction: str, errors: int) -> Prediction:
    return Prediction(
        sample_id=sample,
        speaker_id=speaker,
        reference=reference,
        prediction=prediction,
        score=CharacterScore(errors=errors, reference_characters=2, cer=errors / 2),
        seen_in_mdsc_training=False,
        amortized_latency_ms=1,
        peak_gpu_bytes=None,
    )


class PredictionPairingTests(unittest.TestCase):
    def test_missing_recording_cannot_be_silently_dropped(self) -> None:
        before = (row("a", "speaker-a", "喝水", "水", 1), row("b", "speaker-b", "开门", "开", 1))
        with self.assertRaisesRegex(ValueError, "标识集合"):
            pair_predictions(before, before[:1])

    def test_changed_reference_is_not_a_same_condition_comparison(self) -> None:
        before = (row("a", "speaker-a", "开门", "开", 1),)
        after = (row("a", "speaker-a", "关门", "门", 1),)
        with self.assertRaisesRegex(ValueError, "参考文本"):
            pair_predictions(before, after)

    def test_pairs_by_sample_identity_when_output_order_differs(self) -> None:
        before = (row("a", "speaker-a", "喝水", "水", 1), row("b", "speaker-b", "开门", "开", 1))
        after = (row("b", "speaker-b", "开门", "门", 1), row("a", "speaker-a", "喝水", "喝水", 0))
        paired = pair_predictions(before, after)
        self.assertEqual(
            tuple((score.speaker_id, score.before_errors, score.after_errors) for score in paired),
            (("speaker-a", 1, 0), ("speaker-b", 1, 1)),
        )
