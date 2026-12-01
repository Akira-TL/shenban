import base64
import binascii
from dataclasses import dataclass
from uuid import UUID

from pydantic import AwareDatetime

from shenban.product.errors import ApiModel, FieldError, ProductError
from shenban.product.grants.models import GrantView


class GrantCursor(ApiModel):
    guardian_id: UUID
    child_id: UUID
    created_at: AwareDatetime
    grant_id: UUID

    def encode(self) -> str:
        return base64.urlsafe_b64encode(self.model_dump_json(by_alias=True).encode()).decode().rstrip("=")


@dataclass(frozen=True)
class GrantPage:
    grants: tuple[GrantView, ...]
    next_cursor: str | None


def decode_cursor(cursor: str | None, guardian_id: str, child_id: str) -> GrantCursor | None:
    if cursor is None:
        return None
    try:
        decoded = base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
        value = GrantCursor.model_validate_json(decoded)
        if str(value.guardian_id) != guardian_id or str(value.child_id) != child_id:
            raise ValueError
        return value
    except (ValueError, binascii.Error):
        raise ProductError(
            422,
            "VALIDATION_FAILED",
            "授权列表的继续读取位置已失效，请重新加载",
            (FieldError(field="cursor", code="INVALID_FIELD", message="请从当前儿童的第一页重新读取"),),
        ) from None
