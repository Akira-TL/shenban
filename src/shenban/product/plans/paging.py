import base64
import sqlite3
from datetime import UTC, date, datetime
from uuid import UUID

from pydantic import AwareDatetime

from shenban.product.errors import ApiModel, FieldError, ProductError
from shenban.product.plans.models import PlanStatus, PlanVersion
from shenban.product.plans.store import stored_version


class PlanFilter(ApiModel):
    actor_id: str
    child_id: UUID
    org_id: str | None
    status: PlanStatus | None
    as_of: date


class PlanCursor(ApiModel):
    selection: PlanFilter
    created_at: AwareDatetime
    plan_version_id: UUID

    def encode(self) -> str:
        return base64.urlsafe_b64encode(self.model_dump_json().encode()).decode().rstrip("=")

    @classmethod
    def read(cls, token: str, selection: PlanFilter) -> "PlanCursor":
        try:
            decoded = base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
            value = cls.model_validate_json(decoded)
            if value.selection == selection:
                return value
        except ValueError:
            pass
        raise ProductError(
            422,
            "VALIDATION_FAILED",
            "计划列表的继续读取位置已失效，请重新加载",
            (FieldError(field="cursor", code="INVALID_FIELD", message="请从本列表的第一页重新读取"),),
        )


def read_page(
    conn: sqlite3.Connection,
    selection: PlanFilter,
    token: str | None,
    limit: int,
) -> tuple[tuple[PlanVersion, ...], str | None]:
    cursor = PlanCursor.read(token, selection) if token is not None else None
    boundary = cursor.created_at.timestamp() if cursor is not None else None
    rows = conn.execute(
        "WITH visible AS (SELECT v.*,CASE "
        "WHEN w.status='succeeded' THEN 'withdrawn' "
        "WHEN w.status='queued' THEN 'withdrawing' "
        "WHEN p.plan_version_id IS NULL OR v.status<>'published' THEN v.status "
        "WHEN p.superseded_on<=? OR p.superseded_on<=p.effective_on THEN 'superseded' "
        "WHEN p.effective_on<=? THEN 'active' ELSE 'published' END AS projected_status,p.delivery_id,w.withdrawal_id "
        "FROM product_plan_versions v LEFT JOIN product_plan_publications p USING(plan_version_id) "
        "LEFT JOIN product_plan_withdrawals w ON w.sequence=("
        "SELECT j.sequence FROM product_plan_withdrawals j WHERE j.plan_version_id=v.plan_version_id "
        "ORDER BY j.sequence DESC LIMIT 1) "
        "WHERE v.child_id=? AND (v.version>0 OR v.status='draft')) "
        "SELECT * FROM visible WHERE (? IS NULL OR projected_status=?) "
        "AND (? IS NULL OR (created_at,plan_version_id)<(?,?)) "
        "ORDER BY created_at DESC,plan_version_id DESC LIMIT ?",
        (
            selection.as_of.isoformat(),
            selection.as_of.isoformat(),
            str(selection.child_id),
            selection.status,
            selection.status,
            boundary,
            boundary,
            str(cursor.plan_version_id) if cursor is not None else None,
            limit + 1,
        ),
    ).fetchall()
    plans = tuple(
        stored_version(row).model_copy(
            update={
                "status": row["projected_status"],
                "delivery_id": UUID(row["delivery_id"]) if row["delivery_id"] is not None else None,
                "withdrawal_id": UUID(row["withdrawal_id"]) if row["withdrawal_id"] is not None else None,
            }
        )
        for row in rows[:limit]
    )
    if len(rows) <= limit:
        return plans, None
    last = rows[limit - 1]
    following = PlanCursor(
        selection=selection,
        created_at=datetime.fromtimestamp(last["created_at"], UTC),
        plan_version_id=last["plan_version_id"],
    )
    return plans, following.encode()
