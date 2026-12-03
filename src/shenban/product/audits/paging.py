import base64
import binascii
from dataclasses import dataclass
from uuid import UUID

from pydantic import AwareDatetime, ValidationError

from shenban.product.audits.models import AuditFilters, AuditView
from shenban.product.errors import ApiModel, FieldError, ProductError


class AuditCursor(ApiModel):
    requester_id: UUID
    org_id: UUID | None = None
    child_id: UUID | None = None
    filters: AuditFilters
    server_time: AwareDatetime
    audit_id: UUID

    def encode(self) -> str:
        return base64.urlsafe_b64encode(self.model_dump_json(by_alias=True).encode()).decode().rstrip("=")


def decode_cursor(
    value: str | None, requester_id: str, org_id: UUID | None, filters: AuditFilters, child_id: UUID | None = None
) -> AuditCursor | None:
    if value is None:
        return None
    try:
        if not value or len(value) > 2048:
            raise ValueError
        decoded = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
        cursor = AuditCursor.model_validate_json(decoded)
        if (str(cursor.requester_id), cursor.org_id, cursor.child_id, cursor.filters) != (
            requester_id,
            org_id,
            child_id,
            filters,
        ):
            raise ValueError
        return cursor
    except (ValueError, ValidationError, binascii.Error):
        raise ProductError(
            422,
            "VALIDATION_FAILED",
            "审计列表位置无效，请重新加载",
            (FieldError(field="cursor", code="INVALID_FIELD", message="列表位置与账号、机构或筛选条件不一致"),),
        ) from None


@dataclass(frozen=True)
class AuditPage:
    events: tuple[AuditView, ...]
    next_cursor: str | None
