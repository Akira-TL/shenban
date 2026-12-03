import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from shenban.product.database import ProductSettings, connect
from shenban.product.errors import ProductError
from shenban.product.notifications.models import DeliveryReceipt
from shenban.product.plans.store import stored_version
from shenban.product.recovery.ledger import RecoveryError, attach, binding, require_current

PLAN_EVENT_MATCH = """
o.event_id=d.event_id AND o.event_type='plan.published'
    AND o.resource_id=d.plan_version_id AND o.child_id=d.child_id AND o.resource_version=d.version
"""
PLAN_VERSION_JOIN = """
JOIN product_plan_versions v ON v.plan_version_id=d.plan_version_id AND v.child_id=d.child_id AND v.version=d.version
"""
FAMILY_JOINS = """
JOIN product_children c ON c.child_id=o.child_id
JOIN product_families f ON f.family_id=c.owner_family_id
"""
OPEN_CHILD = """
c.status='active' AND NOT EXISTS (SELECT 1 FROM product_data_deletion_children x WHERE x.child_id=c.child_id)
"""
OPEN_PLAN = "v.status<>'draft' AND v.version>=1"
DELIVERIES = f"""
FROM product_plan_deliveries d JOIN product_outbox o ON {PLAN_EVENT_MATCH}
{PLAN_VERSION_JOIN} {FAMILY_JOINS} WHERE {OPEN_CHILD} AND {OPEN_PLAN}
"""
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
MICROSECOND = timedelta(microseconds=1)


def timestamp_us(value: datetime) -> int:
    return (value - EPOCH) // MICROSECOND


def instant_us(value: int) -> datetime:
    return EPOCH + timedelta(microseconds=value)


@contextmanager
def transaction(settings: ProductSettings, *, write: bool = False) -> Iterator[sqlite3.Connection]:
    with connect(settings) as connection:
        connection.row_factory = sqlite3.Row
        if settings.erasure_ledger_path is not None:
            attach(connection, settings)
        connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        if settings.erasure_ledger_path is not None:
            require_current(connection)
        elif binding(connection) is not None:
            raise RecoveryError("需配置独立的删除清单")
        yield connection


@contextmanager
def request_transaction(settings: ProductSettings, *, write: bool = False) -> Iterator[sqlite3.Connection]:
    try:
        with transaction(settings, write=write) as conn:
            yield conn
    except (OSError, sqlite3.Error, RecoveryError, ValueError, ZoneInfoNotFoundError):
        raise ProductError(503, "SERVICE_UNAVAILABLE", "暂时无法核对计划投递与站内消息", retryable=True) from None


def delivery(conn: sqlite3.Connection, delivery_id: UUID) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute(
        "SELECT d.*,v.plan_id,v.status,v.revision,v.snapshot_json,c.data_origin,o.delivered_at AS event_delivered_at "
        + DELIVERIES
        + " AND d.delivery_id=?",
        (str(delivery_id),),
    ).fetchone()
    if row is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可访问的计划投递")
    return row


def require_effective_delivery(conn: sqlite3.Connection, row: sqlite3.Row, current_zone: str, now: datetime) -> None:
    plan = stored_version(row)
    today = now.astimezone(ZoneInfo(current_zone)).date()
    effective_on = date.fromisoformat(row["effective_on"])
    publication = conn.execute(
        "SELECT effective_at,superseded_on FROM product_plan_publications "
        "WHERE delivery_id=? AND plan_version_id=? AND child_id=? AND version=? AND effective_on=?",
        (row["delivery_id"], row["plan_version_id"], row["child_id"], row["version"], row["effective_on"]),
    ).fetchone()
    if publication is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可访问的计划投递")
    effective_at = datetime.combine(effective_on, time.min, ZoneInfo(plan.timezone)).timestamp()
    if effective_at != publication["effective_at"]:
        raise ValueError("发布的计划生效日和生效时刻不一致")
    superseded = publication["superseded_on"]
    if (
        plan.status not in ("published", "active")
        or not max(plan.start_date, effective_on) <= today <= plan.end_date
        or now.timestamp() < effective_at
        or (superseded is not None and today >= date.fromisoformat(superseded))
    ):
        raise ProductError(409, "STATE_TRANSITION_INVALID", "该计划尚未生效或已不再生效")
    if (
        row["state"] not in ("delivered", "acknowledged")
        or row["delivered_at"] != row["event_delivered_at"]
        or row["delivered_at"] > now.timestamp()
    ):
        raise ProductError(409, "STATE_TRANSITION_INVALID", "该计划尚未送达，请稍后重试", retryable=True)


def receipt(row: sqlite3.Row) -> DeliveryReceipt:
    delivered, acknowledged = row["delivered_at"], row["acknowledged_at"]
    return DeliveryReceipt(
        delivery_id=row["delivery_id"],
        event_id=row["event_id"],
        child_id=row["child_id"],
        plan_version_id=row["plan_version_id"],
        version=row["version"],
        state=row["state"],
        attempts=row["attempts"],
        delivered_at=datetime.fromtimestamp(delivered, UTC) if delivered is not None else None,
        acknowledged_at=datetime.fromtimestamp(acknowledged, UTC) if acknowledged is not None else None,
    )
