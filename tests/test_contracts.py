import unittest

from pydantic import ValidationError

from shenban.asr.contracts import (
    ASRResponse,
    Candidate,
    ConfirmedText,
    PersonalAdaptationRequest,
    PersonalSynthesisRequest,
    PersonalTrainingSample,
    PracticeRequest,
)


class SpeechContractTests(unittest.TestCase):
    def test_unavailable_score_cannot_carry_a_numeric_confidence(self) -> None:
        with self.assertRaises(ValidationError):
            ASRResponse(
                model_version="model-1", transcript_candidates=(Candidate(text="喝水", score=0.68),), latency_ms=1
            )

    def test_personal_adaptation_rejects_cross_profile_recordings_or_confirmations(self) -> None:
        for recording_profile, confirmation_profile in (("profile-b", "profile-a"), ("profile-a", "profile-b")):
            with self.subTest(recording=recording_profile, confirmation=confirmation_profile):
                confirmed = ConfirmedText(
                    text="喝水",
                    source_recording_id="recording-1",
                    speaker_profile_id=confirmation_profile,
                    confirmed_by="user",
                    confirmation_ref="confirmation-1",
                )
                sample = PersonalTrainingSample(
                    recording_id="recording-1",
                    speaker_profile_id=recording_profile,
                    consent_ref="recording-consent",
                    confirmed_text=confirmed,
                )
                with self.assertRaises(ValidationError):
                    PersonalAdaptationRequest(
                        speaker_profile_id="profile-a",
                        training_consent_ref="training-consent",
                        base_model_version="model-1",
                        samples=(sample,),
                    )

    def test_personal_synthesis_rejects_text_from_another_profile(self) -> None:
        confirmed = ConfirmedText(
            text="喝水",
            source_recording_id="recording-1",
            speaker_profile_id="profile-b",
            confirmed_by="user",
            confirmation_ref="confirmation-1",
        )
        with self.assertRaises(ValidationError):
            PersonalSynthesisRequest(
                speaker_profile_id="profile-a",
                voice_profile_version="voice-1",
                voice_consent_ref="voice-consent",
                confirmed_text=confirmed,
            )

    def test_practice_requires_explicit_user_opt_in(self) -> None:
        for payload in (
            '{"speaker_profile_id":"profile-a","report_ref":"report-1"}',
            '{"speaker_profile_id":"profile-a","report_ref":"report-1","user_opt_in":false}',
        ):
            with self.subTest(payload=payload), self.assertRaises(ValidationError):
                PracticeRequest.model_validate_json(payload)
