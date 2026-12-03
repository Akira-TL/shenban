import sqlite3
from dataclasses import dataclass
from uuid import UUID, uuid5

from shenban.product.errors import ApiModel
from shenban.product.notifications.schema import GUARDIAN_EVENT_BINDINGS
from shenban.product.plans.models import PlanVersion
from shenban.product.plans.store import stored_version

PLAN_DERIVED = "plan.derived"

PUBLISHED_VERSION = """
SELECT v.*,p.draft_version_id,o.plan_id AS published_plan_id,o.actor_id AS publisher_id,o.org_id AS publishing_org
FROM product_plan_publications p JOIN product_plan_versions v USING(plan_version_id)
JOIN product_plan_publish_operations o USING(plan_version_id)
WHERE v.plan_version_id=? AND v.child_id=? AND v.child_id=p.child_id AND v.version=p.version
    AND v.version>0 AND v.status<>'draft'
"""


class PlanDerivedEvent(ApiModel):
    original_plan_version_id: UUID


@dataclass(frozen=True)
class DerivedPublication:
    version: int
    occurred_at: float
    original_plan_version_id: UUID
    org_id: str
    author_id: str


def published_version(conn: sqlite3.Connection, child: str, identifier: UUID) -> sqlite3.Row | None:
    rows = conn.execute(PUBLISHED_VERSION, (str(identifier), child)).fetchmany(2)
    return rows[0] if len(rows) == 1 and rows[0]["published_plan_id"] == rows[0]["plan_id"] else None


def professional_organization(conn: sqlite3.Connection, row: sqlite3.Row, plan: PlanVersion) -> str | None:
    author = str(plan.author_id)
    draft_id = row["draft_version_id"]
    history = conn.execute(
        "SELECT actor_id,org_id,snapshot_json FROM product_plan_draft_history WHERE plan_version_id=? AND revision=?",
        (draft_id, plan.revision),
    ).fetchone()
    if history is None:
        org = row["publishing_org"] if row["publisher_id"] == author else None
    else:
        draft = PlanVersion.model_validate_json(history["snapshot_json"])
        if (
            history["actor_id"] != author
            or str(draft.plan_version_id) != draft_id
            or draft.version != 0
            or draft.status != "draft"
            or (draft.plan_id, draft.child_id, draft.revision, draft.source, draft.author_id, draft.derived_from)
            != (plan.plan_id, plan.child_id, plan.revision, plan.source, plan.author_id, plan.derived_from)
        ):
            return None
        org = history["org_id"]
    return str(UUID(org)) if org else None


def derived_publication(conn: sqlite3.Connection, child: str, identifier: UUID) -> DerivedPublication | None:
    row = published_version(conn, child, identifier)
    if row is None:
        return None
    try:
        plan = stored_version(row)
        parent_id, below = plan.derived_from, plan.version
        while parent_id is not None:
            parent_row = published_version(conn, child, parent_id)
            if parent_row is None or parent_row["version"] >= below:
                return None
            parent = stored_version(parent_row)
            if parent.source == "therapist":
                org = professional_organization(conn, parent_row, parent)
                if org is None:
                    return None
                return DerivedPublication(plan.version, row["created_at"], parent_id, org, str(parent.author_id))
            parent_id, below = parent.derived_from, parent.version
    except ValueError:
        return None
    return None


def stage_plan_derived(conn: sqlite3.Connection, child_id: UUID, version_id: UUID) -> None:
    if not conn.in_transaction:
        raise ValueError("专业计划派生通知必须写入发布事务")
    child = str(child_id)
    publication = derived_publication(conn, child, version_id)
    if publication is None:
        return
    event_id = str(uuid5(version_id, PLAN_DERIVED))
    payload = PlanDerivedEvent(original_plan_version_id=publication.original_plan_version_id).model_dump_json(
        by_alias=True
    )
    values = (PLAN_DERIVED, str(version_id), child, publication.version, publication.occurred_at, payload)
    fields = "event_type,resource_id,child_id,resource_version,occurred_at,payload_json"
    created = conn.execute(
        f"INSERT INTO product_outbox (event_id,{fields}) VALUES (?,?,?,?,?,?,?) ON CONFLICT(event_id) DO NOTHING",
        (event_id, *values),
    )
    if created.rowcount == 0:
        existing = conn.execute(f"SELECT {fields} FROM product_outbox WHERE event_id=?", (event_id,)).fetchone()
        if existing is None or tuple(existing) != values:
            raise ValueError("已登记的专业计划派生通知与发布事实不一致")
        return

    conn.execute(
        "INSERT INTO product_notification_targets "
        "(event_id,recipient_id,org_id,membership_id,membership_revision,relationship_id,consent_id) "
        "SELECT o.event_id,m.user_id,m.org_id,m.membership_id,m.revision,g.relationship_id,p.consent_id "
        "FROM product_outbox o "
        + GUARDIAN_EVENT_BINDINGS
        + "JOIN product_memberships m ON m.org_id=? AND m.user_id=? AND m.role='therapist' "
        "AND m.status='active' AND m.activated_at<=o.occurred_at AND m.expires_at>o.occurred_at "
        "AND m.updated_at<=o.occurred_at "
        "JOIN product_organizations k ON k.org_id=m.org_id AND k.status='active' AND k.data_origin=c.data_origin "
        "WHERE o.event_id=? AND c.status='active' "
        "AND NOT EXISTS (SELECT 1 FROM product_data_deletion_children d WHERE d.child_id=c.child_id)",
        (publication.org_id, publication.author_id, event_id),
    )
