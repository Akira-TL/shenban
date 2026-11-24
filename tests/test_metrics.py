import unittest

from shenban.asr.metrics import aggregate_scores, character_errors, normalize_text


class CharacterMetricTests(unittest.TestCase):
    def test_traditional_and_simplified_forms_share_the_reference_script(self) -> None:
        self.assertEqual(character_errors("我要开灯", "我要開燈").errors, 0)

    def test_known_substitution_has_one_error_in_four_characters(self) -> None:
        score = character_errors("我要喝水", "我想喝水")
        self.assertEqual(score.errors, 1)
        self.assertEqual(score.reference_characters, 4)
        self.assertEqual(score.cer, 0.25)

    def test_normalization_removes_pause_punctuation_and_width_variants(self) -> None:
        self.assertEqual(normalize_text("ＡＢC，你好！ <p>"), "abc你好")

    def test_insertions_can_produce_error_rate_above_one(self) -> None:
        score = character_errors("水", "我要喝水")
        self.assertEqual(score.errors, 3)
        self.assertEqual(score.cer, 3.0)

    def test_empty_prediction_counts_all_reference_characters(self) -> None:
        score = character_errors("我要喝水", "")
        self.assertEqual(score.errors, 4)
        self.assertEqual(score.cer, 1.0)

    def test_corpus_score_uses_character_totals_instead_of_average_rates(self) -> None:
        score = aggregate_scores(
            (character_errors("水", "没水"), character_errors("一二三四五六七八九", "一二三四五六七八九"))
        )
        self.assertEqual(score.errors, 1)
        self.assertEqual(score.reference_characters, 10)
        self.assertEqual(score.cer, 0.1)

    def test_empty_normalized_reference_is_an_explicit_error(self) -> None:
        with self.assertRaises(ValueError):
            character_errors("<p>！", "你好")
