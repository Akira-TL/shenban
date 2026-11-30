import base64
import binascii
import sqlite3
from dataclasses import dataclass
from uuid import UUID

from pydantic import AwareDatetime, StrictBool, ValidationError

from shenban.product.children.models import ConsentView
from shenban.product.database import Clock, ProductSettings, connect
from shenban.product.errors import ApiModel, FieldError, ProductError


class ConsentCursor(ApiModel):
    guardian_id: UUID
    child_id: UUID
    include_history: StrictBool
    created_at: AwareDatetime
    consent_id: UUID

    def encode(self) -> str:
        return base64.urlsafe_b64encode(self.model_dump_json(by_alias=True).encode()).decode().rstrip("=")


def decode_cursor(value: str | None, guardian_id: str, child_id: str, include_history: bool) -> ConsentCursor | None:
    if value is None:
        return None
    try:
        if not value or len(value) > 2048:
            raise ValueError
        decoded = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
        cursor = ConsentCursor.model_validate_json(decoded)
        if (str(cursor.guardian_id), str(cursor.child_id), cursor.include_history) != (
            guardian_id,
            child_id,
            include_history,
        ):
            raise ValueError
        return cursor
    except (ValueError, ValidationError, binascii.Error):
        raise ProductError(
            422,
            "VALIDATION_FAILED",
            "同意记录位置无效，请重新加载列表",
            (FieldError(field="cursor", code="INVALID_FIELD", message="列表位置与当前儿童及查询方式不一致"),),
        ) from None


@dataclass(frozen=True)
class ConsentPage:
    consents: tuple[ConsentView, ...]
    next_cursor: str | None


def read_consents(
    settings: ProductSettings,
    clock: Clock,
    guardian_id: str,
    child_id: str,
    *,
    include_history: bool = False,
    limit: int = 20,
    cursor: str | None = None,
) -> ConsentPage:
    position = decode_cursor(cursor, guardian_id, child_id, include_history)
    timestamp = position.created_at.timestamp() if position else None
    consent_id = str(position.consent_id) if position else None
    with connect(settings) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("BEGIN")
        child = connection.execute(
            "SELECT c.data_origin FROM product_children c JOIN guardian_children g ON g.child_id = c.child_id "
            "WHERE g.guardian_id = ? AND c.child_id = ? AND g.status = 'verified' AND c.status = 'active' "
            "AND g.archived_at IS NULL AND g.verified_at IS NOT NULL AND g.verified_at <= ? "
            "AND (? OR c.data_origin = 'real')",
            (guardian_id, child_id, clock().timestamp(), settings.allow_synthetic_data),
        ).fetchone()
        if child is None:
            raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可访问的儿童档案")
        rows = connection.execute(
            "SELECT p.* FROM product_consents p WHERE p.guardian_id = ? AND p.child_id = ? AND p.data_origin = ? "
            "AND (? OR EXISTS (SELECT 1 FROM product_consent_current selected "
            "WHERE selected.guardian_id = p.guardian_id AND selected.child_id = p.child_id "
            "AND selected.purpose = p.purpose AND selected.consent_id = p.consent_id)) "
            "AND (? IS NULL OR p.created_at < ? OR (p.created_at = ? AND p.consent_id < ?)) "
            "ORDER BY p.created_at DESC, p.consent_id DESC LIMIT ?",
            (
                guardian_id,
                child_id,
                child["data_origin"],
                include_history,
                timestamp,
                timestamp,
                timestamp,
                consent_id,
                limit + 1,
            ),
        ).fetchall()
    consents = tuple(ConsentView.model_validate(dict(row)) for row in rows[:limit])
    next_cursor = None
    if len(rows) > limit and consents:
        last = consents[-1]
        next_cursor = ConsentCursor(
            guardian_id=UUID(guardian_id),
            child_id=UUID(child_id),
            include_history=include_history,
            created_at=last.created_at,
            consent_id=UUID(last.consent_id),
        ).encode()
    return ConsentPage(consents=consents, next_cursor=next_cursor)
