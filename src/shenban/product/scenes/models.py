import unicodedata
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, BeforeValidator, Field, model_validator

from shenban.product.errors import ApiModel


def normalized_text(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("场景名称和短语必须是文本")
    return unicodedata.normalize("NFC", value.strip())


def nonblank_phrases(value: object) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        raise ValueError("请按列表提交常用短语")
    phrases: list[str] = []
    for line in value:
        if not isinstance(line, str):
            raise ValueError("每条常用短语必须是文本")
        if line.strip():
            phrases.append(line)
    return tuple(phrases)


Name = Annotated[str, BeforeValidator(normalized_text), Field(min_length=1, max_length=12)]
Phrase = Annotated[str, BeforeValidator(normalized_text), Field(min_length=1, max_length=30)]
Phrases = Annotated[tuple[Phrase, ...], Field(min_length=1, max_length=4)]
SubmittedPhrases = Annotated[Phrases, BeforeValidator(nonblank_phrases)]
Revision = Annotated[int, Field(strict=True, ge=1)]
Origin = Literal["real", "synthetic"]
Action = Literal["create", "update", "delete"]


class SceneView(ApiModel):
    model_config = {"frozen": True}

    scene_id: UUID
    child_id: UUID | None
    name: Name
    phrases: Phrases
    source: Literal["system", "custom"]
    revision: Revision
    created_at: AwareDatetime
    updated_at: AwareDatetime
    created_by: UUID
    data_origin: Origin


class CreateScene(ApiModel):
    name: Name
    phrases: SubmittedPhrases


class PatchScene(ApiModel):
    name: Name | None = None
    phrases: SubmittedPhrases | None = None
    expected_revision: Revision

    @model_validator(mode="after")
    def require_change(self) -> Self:
        fields = self.model_fields_set - {"expected_revision"}
        if not fields or ("name" in fields and self.name is None) or ("phrases" in fields and self.phrases is None):
            raise ValueError("请提供需要修改的名称或短语，不能提交空值")
        return self


class DeleteScene(ApiModel):
    expected_revision: Revision


class SceneCommand(ApiModel):
    model_config = {"frozen": True}

    action: Action
    child_id: UUID
    scene_id: UUID | None = None
    name: Name | None = None
    phrases: Phrases | None = None
    expected_revision: Revision | None = None


class SceneReceipt(ApiModel):
    model_config = {"frozen": True}

    operation_id: UUID
    actor_id: UUID
    action: Action
    result: SceneView
