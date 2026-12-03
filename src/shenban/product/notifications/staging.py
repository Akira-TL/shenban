from __future__ import annotations

import sqlite3
from datetime import date, datetime
from typing import TYPE_CHECKING
from uuid import UUID, uuid5

from shenban.product.errors import ApiModel
from shenban.product.notifications.schema import GUARDIAN_EVENT_BINDINGS

if TYPE_CHECKING:
    from shenban.product.plans.models import PlanVersion

PLAN_PUBLISHED = "plan.published"


class PlanPublishedEvent(ApiModel):
    effective_on: date


def pin_guardian_event(conn: sqlite3.Connection, event_id: UUID) -> None:
    conn.execute(
        "INSERT INTO product_notification_targets "
        "(event_id,recipient_id,org_id,membership_id,membership_revision,relationship_id,consent_id) "
        "SELECT o.event_id,f.primary_guardian_id,NULL,NULL,NULL,g.relationship_id,p.consent_id FROM product_outbox o "
        + GUARDIAN_EVENT_BINDINGS
        + " WHERE o.event_id=? AND c.status='active' "
        "AND NOT EXISTS (SELECT 1 FROM product_data_deletion_children d WHERE d.child_id=c.child_id) "
        "ON CONFLICT(event_id) DO NOTHING",
        (str(event_id),),
    )


def stage_plan_delivery(conn: sqlite3.Connection, plan: PlanVersion, effective_on: date, now: datetime) -> UUID:
    if not conn.in_transaction:
        raise ValueError("计划投递必须写入发布事务")
    if plan.status not in ("published", "active") or effective_on > plan.end_date:
        raise ValueError("只有日期有效的已发布计划版本可以投递")
    if now.utcoffset() is None:
        raise ValueError("计划发布时间必须包含时区")

    version_id, child_id = str(plan.plan_version_id), str(plan.child_id)
    identifiers = (version_id, child_id, plan.version)
    exists = conn.execute(
        "SELECT 1 FROM product_plan_versions v JOIN product_children c ON c.child_id=v.child_id "
        "WHERE v.plan_version_id=? AND v.child_id=? AND v.version=? AND v.plan_id=? "
        "AND v.status IN ('published','active') AND c.status='active'",
        (*identifiers, str(plan.plan_id)),
    ).fetchone()
    if exists is None:
        raise ValueError("投递必须引用已写入同一事务的计划版本和儿童")

    event_id = uuid5(plan.plan_version_id, PLAN_PUBLISHED)
    delivery_id = uuid5(event_id, child_id)
    payload = PlanPublishedEvent(effective_on=effective_on).model_dump_json(by_alias=True)
    conn.execute(
        "INSERT INTO product_outbox "
        "(event_id,event_type,resource_id,child_id,resource_version,occurred_at,payload_json) "
        "VALUES (?,?,?,?,?,?,?) ON CONFLICT(event_id) DO NOTHING",
        (str(event_id), PLAN_PUBLISHED, *identifiers, now.timestamp(), payload),
    )
    conn.execute(
        "INSERT INTO product_plan_deliveries "
        "(delivery_id,event_id,plan_version_id,child_id,version,effective_on,state,attempts,next_attempt_at) "
        "VALUES (?,?,?,?,?,?,'pending',0,?) ON CONFLICT(delivery_id) DO NOTHING",
        (str(delivery_id), str(event_id), *identifiers, effective_on.isoformat(), now.timestamp()),
    )
    recorded = conn.execute(
        "SELECT 1 FROM product_plan_deliveries d JOIN product_outbox o ON o.event_id=d.event_id "
        "AND o.resource_id=d.plan_version_id AND o.child_id=d.child_id AND o.resource_version=d.version "
        "WHERE d.delivery_id=? AND d.event_id=? AND d.plan_version_id=? AND d.child_id=? "
        "AND d.version=? AND d.effective_on=? AND o.event_type=? AND o.payload_json=?",
        (str(delivery_id), str(event_id), *identifiers, effective_on.isoformat(), PLAN_PUBLISHED, payload),
    ).fetchone()
    if recorded is None:
        raise ValueError("已登记的计划事件或投递与发布内容不一致")
    return delivery_id
