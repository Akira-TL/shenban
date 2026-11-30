import base64
import binascii
from dataclasses import dataclass
from uuid import UUID

from pydantic import AwareDatetime, ValidationError

from shenban.product.children.models import ChildView
from shenban.product.errors import ApiModel, FieldError, ProductError


class ChildCursor(ApiModel):
    guardian_id: UUID
    query: str
    created_at: AwareDatetime
    child_id: UUID

    def encode(self) -> str:
        return base64.urlsafe_b64encode(self.model_dump_json(by_alias=True).encode()).decode().rstrip("=")


def decode_cursor(value: str | None, guardian_id: str, query: str) -> ChildCursor | None:
    if value is None:
        return None
    try:
        if len(value) > 2048:
            raise ValueError
        decoded = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
        cursor = ChildCursor.model_validate_json(decoded)
        if str(cursor.guardian_id) != guardian_id or cursor.query != query:
            raise ValueError
        return cursor
    except (ValueError, ValidationError, binascii.Error):
        raise ProductError(
            422,
            "VALIDATION_FAILED",
            "列表位置无效，请重新加载列表",
            (FieldError(field="cursor", code="INVALID_FIELD", message="列表位置与当前查询不一致"),),
        ) from None


@dataclass(frozen=True)
class ChildPage:
    children: tuple[ChildView, ...]
    next_cursor: str | None
