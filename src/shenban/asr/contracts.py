import json
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, Field, model_validator

from shenban.records import PreparedSample, Record

NonEmpty = Annotated[str, Field(min_length=1)]
ProfileId = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]


class AudioMetadata(Record):
    recording_id: NonEmpty
    container: Literal["wav", "pcm"]
    sample_rate: Literal[16000] = 16000
    channels: Literal[1] = 1
    sample_width: Literal[2] = 2
    speaker_profile_id: ProfileId | None = None
    consent_ref: NonEmpty | None = None
    session_id: NonEmpty | None = None
    recorded_at: AwareDatetime | None = None


class Candidate(Record):
    text: NonEmpty
    score: float | None = None


class SpeechSegment(Record):
    text: NonEmpty
    start_seconds: float = Field(ge=0)
    end_seconds: float = Field(gt=0)

    @model_validator(mode="after")
    def ordered_times(self) -> Self:
        if self.end_seconds <= self.start_seconds:
            raise ValueError("时间段结束必须晚于开始")
        return self


class ASRResponse(Record):
    model_version: NonEmpty
    speaker_profile_id: ProfileId | None = None
    personal_adapter_version: NonEmpty | None = None
    transcript_candidates: tuple[Candidate, ...] = ()
    score_type: Literal["unavailable", "uncalibrated_model_score"] = "unavailable"
    decision: Literal["needs_confirmation", "unavailable"] = "needs_confirmation"
    speech_segments: tuple[SpeechSegment, ...] = ()
    phoneme_analysis_available: Literal[False] = False
    latency_ms: float = Field(ge=0)
    failure_reason: NonEmpty | None = None

    @model_validator(mode="after")
    def consistent_capabilities(self) -> Self:
        if self.score_type == "unavailable" and any(item.score is not None for item in self.transcript_candidates):
            raise ValueError("未提供模型分数时不得填入数值置信度")
        if self.score_type == "uncalibrated_model_score" and any(
            item.score is None for item in self.transcript_candidates
        ):
            raise ValueError("分数类型必须与候选值一致")
        if self.personal_adapter_version is not None and self.speaker_profile_id is None:
            raise ValueError("个人适配必须关联独立档案")
        if self.decision == "needs_confirmation" and not self.transcript_candidates:
            raise ValueError("没有候选文字时应表达不可用及其原因")
        if self.decision == "unavailable" and self.failure_reason is None:
            raise ValueError("不可用结果必须说明原因")
        return self


class ConfirmedText(Record):
    text: NonEmpty
    source_recording_id: NonEmpty
    speaker_profile_id: ProfileId | None
    confirmed_by: Literal["user", "authorized_caregiver"]
    confirmation_ref: NonEmpty


class PersonalTrainingSample(Record):
    recording_id: NonEmpty
    speaker_profile_id: ProfileId
    consent_ref: NonEmpty
    confirmed_text: ConfirmedText


class PersonalAdaptationRequest(Record):
    speaker_profile_id: ProfileId
    training_consent_ref: NonEmpty
    base_model_version: NonEmpty
    previous_adapter_version: NonEmpty | None = None
    samples: tuple[PersonalTrainingSample, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def single_profile(self) -> Self:
        for sample in self.samples:
            if (
                sample.speaker_profile_id != self.speaker_profile_id
                or sample.confirmed_text.speaker_profile_id != self.speaker_profile_id
            ):
                raise ValueError("个人适配不得混入其他档案的录音或确认")
            if sample.confirmed_text.source_recording_id != sample.recording_id:
                raise ValueError("确认文字必须对应同一份录音")
        return self


class PersonalSynthesisRequest(Record):
    speaker_profile_id: ProfileId
    voice_profile_version: NonEmpty
    voice_consent_ref: NonEmpty
    confirmed_text: ConfirmedText

    @model_validator(mode="after")
    def confirmed_profile(self) -> Self:
        if self.confirmed_text.speaker_profile_id != self.speaker_profile_id:
            raise ValueError("个人音色与确认文字必须归属同一档案")
        return self


class PhonemeAssessmentRequest(Record):
    speaker_profile_id: ProfileId
    recording_id: NonEmpty
    assessment_consent_ref: NonEmpty
    target_text: NonEmpty
    target_pinyin: NonEmpty


class PracticeRequest(Record):
    speaker_profile_id: ProfileId
    report_ref: NonEmpty
    user_opt_in: Literal[True]


def main() -> None:
    directory = Path("docs/contracts")
    directory.mkdir(parents=True, exist_ok=True)
    models = (
        AudioMetadata,
        ASRResponse,
        ConfirmedText,
        PreparedSample,
        PersonalAdaptationRequest,
        PersonalSynthesisRequest,
        PhonemeAssessmentRequest,
        PracticeRequest,
    )
    for model in models:
        schema = json.dumps(model.model_json_schema(), ensure_ascii=False, indent=2)
        (directory / f"{model.__name__}.schema.json").write_text(schema + "\n")
    print(f"已导出 {len(models)} 份强类型结构定义。")


if __name__ == "__main__":
    main()
