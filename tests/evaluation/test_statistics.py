import unittest

from shenban.asr.evaluation.statistics import PairedSpeakerScore, paired_interval


class PairedIntervalTests(unittest.TestCase):
    def test_speakers_are_paired_and_characters_weight_the_point_estimate(self) -> None:
        scores = (
            PairedSpeakerScore(speaker_id="a", samples=1, reference_characters=10, before_errors=10, after_errors=0),
            PairedSpeakerScore(speaker_id="b", samples=1, reference_characters=90, before_errors=0, after_errors=0),
        )
        interval = paired_interval(scores, resamples=10000, seed=20261125)
        self.assertEqual(interval.estimate, -0.1)
        self.assertEqual(interval.lower, -1.0)
        self.assertEqual(interval.upper, 0.0)

    def test_identical_paired_models_have_no_artificial_between_model_variation(self) -> None:
        scores = (
            PairedSpeakerScore(speaker_id="a", samples=1, reference_characters=10, before_errors=10, after_errors=10),
            PairedSpeakerScore(speaker_id="b", samples=1, reference_characters=90, before_errors=0, after_errors=0),
        )
        interval = paired_interval(scores)
        self.assertEqual((interval.estimate, interval.lower, interval.upper), (0.0, 0.0, 0.0))
