import sqlite3
from datetime import datetime
from uuid import UUID, uuid5

from shenban.product.errors import ApiModel

REPORT_SIGNED = "report.signed"
SIGNED_REPORT = (
    "SELECT 1 FROM main.product_report_versions v "
    "WHERE v.status='signed' AND typeof(v.version)='integer' AND v.version>=1 "
)
SIGNED_REPORT_EVENT = (
    f"o.event_type='{REPORT_SIGNED}' AND typeof(o.resource_version)='integer' AND EXISTS ("
    + SIGNED_REPORT
    + "AND v.report_version_id=o.resource_id AND v.child_id=o.child_id AND v.version=o.resource_version)"
)


class ReportSignedEvent(ApiModel):
    request_id: str


def report_event_id(report_version_id: UUID) -> UUID:
    return uuid5(report_version_id, REPORT_SIGNED)


def report_source_exists(conn: sqlite3.Connection) -> bool:
    exists = conn.execute(
        "SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name='product_report_versions'"
    ).fetchone()
    return exists is not None


def enqueue_report_event(
    conn: sqlite3.Connection, *, child_id: UUID, report_version_id: UUID, version: int, request_id: str, now: datetime
) -> UUID:
    if not conn.in_transaction:
        raise ValueError("报告通知事件必须写入签发事务")
    if type(version) is not int or version < 1 or now.utcoffset() is None:
        raise ValueError("报告通知事件需要正整数版本和含时区的签发时间")
    identifiers = (str(report_version_id), str(child_id), version)
    if (
        not report_source_exists(conn)
        or conn.execute(
            SIGNED_REPORT + "AND v.report_version_id=? AND v.child_id=? AND v.version=?",
            identifiers,
        ).fetchone()
        is None
    ):
        raise ValueError("报告通知事件必须引用同一儿童已签发的确切报告版本")

    event_id = report_event_id(report_version_id)
    event = (str(event_id), REPORT_SIGNED, *identifiers)
    payload = ReportSignedEvent(request_id=request_id).model_dump_json(by_alias=True)
    conn.execute(
        "INSERT INTO product_outbox "
        "(event_id,event_type,resource_id,child_id,resource_version,occurred_at,payload_json) "
        "VALUES (?,?,?,?,?,?,?) ON CONFLICT(event_id) DO NOTHING",
        (*event, now.timestamp(), payload),
    )
    recorded = conn.execute(
        "SELECT 1 FROM product_outbox WHERE event_id=? AND event_type=? AND resource_id=? AND child_id=? "
        "AND resource_version=? AND typeof(resource_version)='integer'",
        event,
    ).fetchone()
    if recorded is None:
        raise ValueError("已登记事件与签发的报告版本不一致")
    return event_id
