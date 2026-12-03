import unicodedata
from datetime import date as Date
from datetime import timedelta
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, field_validator

from shenban.product.errors import ApiModel, FieldError, ProductError
from shenban.product.responses import ApiMeta, ApiReply

Week = Literal["current", "previous"]
ObservationRevision = Annotated[int, Field(strict=True, ge=1)]
ObservationText = Annotated[str, Field(strict=True, min_length=1, max_length=2000, repr=False)]


class ObservationInput(ApiModel):
    date: Date
    text: ObservationText

    @field_validator("date", mode="before")
    @classmethod
    def calendar_date(cls, value: object) -> Date:
        if isinstance(value, str):
            parsed = Date.fromisoformat(value)
            if parsed.isoformat() == value:
                return parsed
        raise ValueError("观察日期须使用 YYYY-MM-DD 格式")

    @field_validator("text", mode="before")
    @classmethod
    def normalize(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("家庭观察须为文字")
        text = unicodedata.normalize("NFC", value.strip())
        if "\x00" in text or any(0xD800 <= ord(character) <= 0xDFFF for character in text):
            raise ValueError("家庭观察含有无法保存的字符")
        return text


class ObservationEdit(ObservationInput):
    expected_revision: ObservationRevision


class FamilyObservation(ApiModel):
    observation_id: UUID
    child_id: UUID
    author_id: UUID
    date: Date
    text: ObservationText
    revision: ObservationRevision


class ObservationPeriod(ApiModel):
    start: Date
    end: Date
    timezone: str


class ObservationMeta(ApiMeta):
    today: Date
    timezone: str
    period: ObservationPeriod | None


class ObservationPage(ApiReply[tuple[FamilyObservation, ...]]):
    meta: ObservationMeta


class ObservationFilter(ApiModel):
    start: Date | None = None
    end: Date | None = None
    week: Week | None = None
    limit: int = 20
    cursor: str | None = None

    def period(self, today: Date, timezone: str) -> ObservationPeriod | None:
        if self.week is not None:
            if self.start is not None or self.end is not None:
                raise invalid_field("week", "请使用家庭周或起止日期中的一种")
            monday = today - timedelta(days=today.weekday())
            start = monday - timedelta(days=7) if self.week == "previous" else monday
            return ObservationPeriod(start=start, end=start + timedelta(days=6), timezone=timezone)
        if self.start is None or self.end is None:
            return None
        if self.start > self.end:
            raise invalid_field("end", "结束日期不能早于开始日期")
        return ObservationPeriod(start=self.start, end=self.end, timezone=timezone)


def invalid_field(field: str, message: str) -> ProductError:
    return ProductError(
        422, "VALIDATION_FAILED", message, (FieldError(field=field, code="INVALID_FIELD", message=message),)
    )
