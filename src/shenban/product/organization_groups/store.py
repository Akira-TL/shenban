import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from shenban.product.audit_schema import AuditDiff
from shenban.product.errors import ProductError
from shenban.product.identity.models import MembershipView
from shenban.product.organization_groups.models import GroupView

GROUP_FROM = (
    " FROM product_organization_groups g JOIN product_organizations o ON o.org_id = g.org_id "
    "WHERE o.status = 'active' AND g.org_id = ?"
)
DEFAULT_TIMEZONE = "Asia/Shanghai"


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def missing_group() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "没有当前机构可访问的班组")


def group(conn: sqlite3.Connection, org_id: str, group_id: UUID) -> GroupView | None:
    row = conn.execute(
        "SELECT g.name, g.revision" + GROUP_FROM + " AND g.group_id = ?", (org_id, str(group_id))
    ).fetchone()
    return GroupView(group_id=group_id, name=row[0], revision=row[1]) if row is not None else None


def require_group(conn: sqlite3.Connection, member: MembershipView, group_id: UUID) -> None:
    if (
        member.status != "active"
        or (member.org_id not in member.resources and str(group_id) not in member.resources)
        or not _table_exists(conn, "product_organization_groups")
        or group(conn, member.org_id, group_id) is None
    ):
        raise missing_group()


def _groups_have_child(conn: sqlite3.Connection, org_id: str, group_ids: tuple[str, ...], child_id: str) -> bool:
    if not group_ids or not _table_exists(conn, "product_organization_groups"):
        return False
    return (
        conn.execute(
            "SELECT 1 FROM product_organization_group_children gc "
            "JOIN product_organization_groups g ON g.group_id = gc.group_id "
            "JOIN product_organizations o ON o.org_id = g.org_id "
            "JOIN product_children c ON c.child_id = gc.child_id AND c.data_origin = o.data_origin "
            "WHERE g.org_id = ? AND gc.child_id = ? AND c.status = 'active' AND o.status = 'active' "
            "AND g.group_id IN (SELECT value FROM json_each(?)) LIMIT 1",
            (org_id, child_id, json.dumps(group_ids)),
        ).fetchone()
        is not None
    )


def group_has_child(conn: sqlite3.Connection, org_id: str, group_id: UUID, child_id: str) -> bool:
    return _groups_have_child(conn, org_id, (str(group_id),), child_id)


def member_has_child(conn: sqlite3.Connection, member: MembershipView, child_id: str) -> bool:
    if member.org_id in member.resources:
        return True
    if child_id in member.resources and (
        not _table_exists(conn, "product_organization_groups")
        or conn.execute("SELECT 1 FROM product_organization_groups WHERE group_id = ?", (child_id,)).fetchone() is None
    ):
        return True
    return _groups_have_child(conn, member.org_id, member.resources, child_id)


def organization_timezone(conn: sqlite3.Connection, org_id: str) -> str:
    if not _table_exists(conn, "product_organization_timezones"):
        return DEFAULT_TIMEZONE
    row = conn.execute("SELECT timezone FROM product_organization_timezones WHERE org_id = ?", (org_id,)).fetchone()
    if row is None:
        return DEFAULT_TIMEZONE
    try:
        return ZoneInfo(row[0]).key
    except (ValueError, ZoneInfoNotFoundError):
        raise ProductError(503, "SERVICE_UNAVAILABLE", "机构时区配置暂不可用，请联系管理员") from None


def organization_groups(conn: sqlite3.Connection, org_id: str, resources: tuple[str, ...]) -> tuple[GroupView, ...]:
    if not _table_exists(conn, "product_organization_groups"):
        return ()
    rows = conn.execute(
        "SELECT g.group_id, g.name, g.revision"
        + GROUP_FROM
        + " AND (? OR g.group_id IN (SELECT value FROM json_each(?))) ORDER BY g.name, g.group_id",
        (org_id, org_id in resources, json.dumps(resources)),
    )
    return tuple(GroupView(group_id=UUID(row[0]), name=row[1], revision=row[2]) for row in rows)


def require_new_group_id(conn: sqlite3.Connection, group_id: UUID) -> None:
    value = str(group_id)
    if (
        conn.execute(
            "SELECT group_id FROM product_organization_groups WHERE group_id = ? "
            "UNION ALL SELECT org_id FROM product_organizations WHERE org_id = ? "
            "UNION ALL SELECT child_id FROM product_children WHERE child_id = ?",
            (value, value, value),
        ).fetchone()
        is not None
    ):
        raise missing_group()


@dataclass(frozen=True)
class GroupOperation:
    operation_id: str
    result: GroupView


def read_operation(
    conn: sqlite3.Connection, member: MembershipView, group_id: UUID, key_digest: str, request_digest: str
) -> GroupOperation | None:
    row = conn.execute(
        "SELECT group_id, request_digest, operation_id, name, revision FROM product_organization_group_operations "
        "WHERE actor_id = ? AND org_id = ? AND key_digest = ?",
        (member.user_id, member.org_id, key_digest),
    ).fetchone()
    if row is None:
        return None
    if (row[0], row[1]) != (str(group_id), request_digest):
        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "原提交标识已用于不同的班组或配置内容")
    return GroupOperation(row[2], GroupView(group_id=group_id, name=row[3], revision=row[4]))


def save_operation(
    conn: sqlite3.Connection, member: MembershipView, result: GroupView, key_digest: str, request_digest: str
) -> GroupOperation:
    operation_id = str(uuid4())
    conn.execute(
        "INSERT INTO product_organization_group_operations "
        "(actor_id, org_id, group_id, key_digest, request_digest, operation_id, name, revision) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            member.user_id,
            member.org_id,
            str(result.group_id),
            key_digest,
            request_digest,
            operation_id,
            result.name,
            result.revision,
        ),
    )
    return GroupOperation(operation_id, result)


def configured_children(conn: sqlite3.Connection, group_id: UUID) -> tuple[str, ...]:
    rows = conn.execute(
        "SELECT child_id FROM product_organization_group_children WHERE group_id = ? ORDER BY child_id",
        (str(group_id),),
    )
    return tuple(row[0] for row in rows)


def set_children(conn: sqlite3.Connection, group_id: UUID, sources: tuple[tuple[str, str], ...]) -> None:
    key = str(group_id)
    conn.execute("DELETE FROM product_organization_group_children WHERE group_id = ?", (key,))
    conn.executemany(
        "INSERT INTO product_organization_group_children (group_id, child_id, source_grant_id) VALUES (?, ?, ?)",
        ((key, child_id, source_grant_id) for child_id, source_grant_id in sources),
    )


def write_group(
    conn: sqlite3.Connection,
    member: MembershipView,
    result: GroupView,
    fields: tuple[str, ...],
    request_id: str,
    now: datetime,
) -> None:
    group_id = str(result.group_id)
    if result.revision == 1:
        conn.execute(
            "INSERT INTO product_organization_groups (group_id, org_id, name, revision) VALUES (?, ?, ?, 1)",
            (group_id, member.org_id, result.name),
        )
        action = "organization_group.created"
    else:
        changed = conn.execute(
            "UPDATE product_organization_groups SET name = ?, revision = ? "
            "WHERE org_id = ? AND group_id = ? AND revision = ?",
            (result.name, result.revision, member.org_id, group_id, result.revision - 1),
        ).rowcount
        if changed != 1:
            raise ProductError(409, "REVISION_CONFLICT", "班组版本已有变化，请保留草稿并重新读取")
        action = "organization_group.updated"
    conn.execute(
        "INSERT INTO product_audit_events "
        "(audit_id, actor_id, org_id, child_id, resource_type, resource_id, action, diff, purpose, "
        "request_id, server_time, result) VALUES (?, ?, ?, NULL, 'organization_group', ?, ?, ?, NULL, ?, ?, 'success')",
        (
            str(uuid4()),
            member.user_id,
            member.org_id,
            group_id,
            action,
            AuditDiff(fields=fields, revision=result.revision).model_dump_json(by_alias=True),
            request_id,
            now.timestamp(),
        ),
    )
