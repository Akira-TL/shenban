import unicodedata
from datetime import date
from typing import Annotated, Literal, Self

from pydantic import Field, field_validator, model_validator

from shenban.product.children.models import ChildView, Gender
from shenban.product.errors import ApiModel

Action = Literal["update", "archive"]


class ProfilePatch(ApiModel):
    nickname: str | None = None
    birth_date: date | None = None
    age_years: Annotated[int | None, Field(strict=True)] = None
    gender: Gender | None = None
    avatar_asset_id: str | None = None
    expected_revision: Annotated[int, Field(strict=True, ge=1)]

    @field_validator("nickname")
    @classmethod
    def normalize_name(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("昵称不能置空")
        return unicodedata.normalize("NFC", value.strip())

    @field_validator("gender")
    @classmethod
    def nonnull_gender(cls, value: Gender | None) -> Gender:
        if value is None:
            raise ValueError("性别不能置空，可选择不透露")
        return value

    @model_validator(mode="after")
    def meaningful(self) -> Self:
        if not self.model_fields_set - {"expected_revision"}:
            raise ValueError("至少修改一项档案字段")
        return self


class ChildOperation(ApiModel):
    operation_id: str
    child_id: str
    action: Action
    status: Literal["completed"] = "completed"
    result: ChildView


class ArchiveChild(ApiModel):
    reason: Annotated[str, Field(min_length=1, max_length=2000)]
    expected_revision: Annotated[int, Field(strict=True, ge=1)]

    @field_validator("reason", mode="before")
    @classmethod
    def normalize_reason(cls, value: object) -> object:
        return unicodedata.normalize("NFC", value.strip()) if isinstance(value, str) else value
