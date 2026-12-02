from typing import Annotated, Literal, Self
from uuid import UUID, uuid5

from pydantic import AwareDatetime, BeforeValidator, ConfigDict, Field, model_validator

from shenban.product.errors import ApiModel
from shenban.product.scenes.models import Name, Origin, Phrases, Revision, normalized_text

Source = Literal["text", "phrase", "audio"]
ExpressionStatus = Literal["submitted", "recognizing", "awaiting_confirmation", "failed", "cancelled", "confirmed"]
Text = Annotated[str, BeforeValidator(normalized_text), Field(min_length=1, max_length=500)]
ExactPhrase = Annotated[str, Field(strict=True, min_length=1, max_length=30)]


class FrozenModel(ApiModel):
    model_config = ConfigDict(frozen=True)


class TextInput(FrozenModel):
    source: Literal["text"]
    scene_id: UUID
    text: Text


class PhraseInput(FrozenModel):
    source: Literal["phrase"]
    scene_id: UUID
    phrase_id: UUID | None = None
    text: ExactPhrase | None = None

    @model_validator(mode="after")
    def single_selection(self) -> Self:
        fields = self.model_fields_set.intersection(("phrase_id", "text"))
        if len(fields) != 1 or (self.phrase_id is None and self.text is None):
            raise ValueError("请选择一个短语标识或一条场景中的原文")
        return self


class AudioInput(FrozenModel):
    source: Literal["audio"]
    scene_id: UUID
    recording_id: UUID


CreateExpression = Annotated[TextInput | PhraseInput | AudioInput, Field(discriminator="source")]


class SceneSnapshot(FrozenModel):
    scene_id: UUID
    name: Name
    source: Literal["system", "custom"]
    revision: Revision
    phrases: Phrases


class PhraseChoice(FrozenModel):
    phrase_id: UUID
    text: ExactPhrase


class SceneChoices(FrozenModel):
    child_id: UUID
    scene_id: UUID
    scene_revision: Revision
    phrases: tuple[PhraseChoice, ...]


class RecordingSnapshot(FrozenModel):
    recording_id: UUID
    revision: Revision
    purpose: Literal["service"]
    duration_ms: Annotated[int, Field(strict=True, gt=0)]


def candidate_ids(session_id: UUID, candidates: tuple[str, ...]) -> tuple[UUID, ...]:
    return tuple(uuid5(session_id, f"candidate:{index}:{text}") for index, text in enumerate(candidates))


class ExpressionSession(FrozenModel):
    session_id: UUID
    child_id: UUID
    scene_id: UUID
    scene_snapshot: SceneSnapshot
    source: Source
    source_text: str | None
    phrase_id: UUID | None
    recording_id: UUID | None
    recording_snapshot: RecordingSnapshot | None
    raw_text: str | None = None
    candidates: tuple[str, ...] = ()
    candidate_ids: tuple[UUID, ...] = ()
    edit_draft: str | None
    inference_job_id: UUID | None = None
    model_version: str | None = None
    confidence: Annotated[float, Field(ge=0, le=1)] | None = None
    confirmed_text: str | None = None
    confirmed_revision: Revision | None = None
    status: ExpressionStatus
    revision: Revision
    created_at: AwareDatetime
    updated_at: AwareDatetime
    created_by: UUID
    data_origin: Origin

    @model_validator(mode="after")
    def source_facts(self) -> Self:
        if self.scene_id != self.scene_snapshot.scene_id:
            raise ValueError("场景快照与会话来源不一致")
        if self.candidate_ids and self.candidate_ids != candidate_ids(self.session_id, self.candidates):
            raise ValueError("候选标识与原识别不一致")
        if self.status == "confirmed":
            if not self.confirmed_text or self.confirmed_revision != self.revision:
                raise ValueError("确认文本需要与确认版本绑定")
        elif self.confirmed_text is not None or self.confirmed_revision is not None:
            raise ValueError("未确认会话不能带有确认结果")
        if self.source == "audio":
            if self.recording_snapshot is None or self.recording_snapshot.recording_id != self.recording_id:
                raise ValueError("音频来源缺少匹配的录音快照")
            if self.source_text is not None or self.phrase_id is not None:
                raise ValueError("音频来源含有不属于录音的输入")
            if self.status in ("recognizing", "failed", "awaiting_confirmation") and self.inference_job_id is None:
                raise ValueError("音频识别状态缺少任务标识")
            if self.status == "awaiting_confirmation" and not (
                self.raw_text and self.candidates and self.model_version
            ):
                raise ValueError("进入核对前需要实际识别结果")
            if self.status in ("submitted", "recognizing", "failed") and (
                self.raw_text is not None or self.candidates or self.model_version is not None
            ):
                raise ValueError("未完成的识别不能带有转写结果")
        else:
            if not self.source_text or self.recording_id is not None or self.recording_snapshot is not None:
                raise ValueError("文字或短语来源需要独立的原输入")
            if (
                self.raw_text is not None
                or self.candidates
                or self.inference_job_id is not None
                or self.model_version is not None
                or self.confidence is not None
            ):
                raise ValueError("文字或快捷短语不能带有识别结果")
            if (self.source == "phrase") != (self.phrase_id is not None):
                raise ValueError("来源与选中的短语标识不一致")
        if self.revision == 1 and (
            self.status != ("submitted" if self.source == "audio" else "awaiting_confirmation")
            or self.edit_draft != self.source_text
            or self.raw_text is not None
            or self.candidates
            or self.inference_job_id is not None
            or self.model_version is not None
            or self.confidence is not None
            or self.confirmed_text is not None
            or self.confirmed_revision is not None
        ):
            raise ValueError("创建回执与原输入或未确认状态不一致")
        return self


class ExpressionOperation(FrozenModel):
    operation_id: UUID
    child_id: UUID
    result: ExpressionSession
