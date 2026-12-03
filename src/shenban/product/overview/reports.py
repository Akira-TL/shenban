from datetime import datetime
from uuid import UUID

from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.overview.models import MetricPeriod
from shenban.product.reports.repository import find
from shenban.product.reports.service import Reports


def recent_signed_version_id(
    reports: Reports,
    session: ActiveSession,
    child_id: UUID,
    org_id: str | None,
    period: MetricPeriod,
    now: datetime,
) -> UUID | None:
    try:
        with reports.transaction() as conn:
            row = conn.execute(
                "SELECT report_version_id,org_id FROM product_report_versions "
                "WHERE child_id=? AND (? IS NULL OR org_id=?) "
                "AND status='signed' AND updated_at<=? AND period_end>=? AND period_start<=? "
                "ORDER BY updated_at DESC,version DESC,report_version_id DESC LIMIT 1",
                (str(child_id), org_id, org_id, now.timestamp(), period.start.isoformat(), period.end.isoformat()),
            ).fetchone()
            if row is None:
                return None
            version_id = UUID(row["report_version_id"])
            reports.permissions.read(
                conn,
                session,
                child_id,
                UUID(org_id) if org_id is not None else None,
                UUID(row["org_id"]),
                version_id,
            )
            record = find(conn, version_id)
            return record.view.report_version_id if record is not None else None
    except ProductError as error:
        if error.status not in (403, 404, 503):
            raise
        return None
