import base64
import binascii
from typing import Annotated
from uuid import UUID

from pydantic import Field, FiniteFloat, StrictBool

from shenban.product.errors import ApiModel, FieldError, ProductError


class FamilyMemberCursor(ApiModel):
    actor_id: UUID
    child_id: UUID
    include_history: StrictBool
    created_at: Annotated[FiniteFloat, Field(strict=True)]
    relationship_id: UUID

    def encode(self) -> str:
        return base64.urlsafe_b64encode(self.model_dump_json(by_alias=True).encode()).decode().rstrip("=")


def decode_cursor(value: str | None, actor_id: str, child_id: str, include_history: bool) -> FamilyMemberCursor | None:
    if value is None:
        return None
    try:
        if not value or len(value) > 2048:
            raise ValueError
        decoded = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
        cursor = FamilyMemberCursor.model_validate_json(decoded)
        if (str(cursor.actor_id), str(cursor.child_id), cursor.include_history) != (
            actor_id,
            child_id,
            include_history,
        ):
            raise ValueError
        return cursor
    except (ValueError, binascii.Error):
        raise ProductError(
            422,
            "VALIDATION_FAILED",
            "家庭成员列表位置无效，请从第一页重新读取",
            (FieldError(field="cursor", code="INVALID_FIELD", message="列表位置须与当前账号、儿童及历史选项一致"),),
        ) from None
