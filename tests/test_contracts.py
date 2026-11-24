import unittest

from pydantic import ValidationError

from shenban.asr.contracts import ASRResponse, Candidate


class SpeechContractTests(unittest.TestCase):
    def test_unavailable_score_cannot_carry_a_numeric_confidence(self) -> None:
        with self.assertRaises(ValidationError):
            ASRResponse(
                model_version="model-1", transcript_candidates=(Candidate(text="喝水", score=0.68),), latency_ms=1
            )
