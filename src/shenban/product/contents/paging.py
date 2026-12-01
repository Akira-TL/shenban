import base64
from uuid import UUID

from pydantic import AwareDatetime

from shenban.product.contents.models import ContentType, Label, Locale, Positive
from shenban.product.errors import ApiModel, ProductError


class Filters(ApiModel):
    type: ContentType
    locale: Locale
    category: Label | None = None
    age_band: Label | None = None


class CatalogCursor(ApiModel):
    actor_id: UUID
    filters: Filters
    ceiling: Positive
    published_at: AwareDatetime
    version_id: UUID

    def encode(self) -> str:
        return base64.urlsafe_b64encode(self.model_dump_json().encode()).decode().rstrip("=")

    @classmethod
    def read(cls, value: str, actor_id: UUID, filters: Filters) -> "CatalogCursor":
        try:
            raw = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
            cursor = cls.model_validate_json(raw)
            if cursor.actor_id != actor_id or cursor.filters != filters or cursor.encode() != value:
                raise ValueError
            return cursor
        except ValueError:
            raise ProductError(422, "VALIDATION_FAILED", "目录位置与当前读者或筛选条件不一致，请重新读取") from None
