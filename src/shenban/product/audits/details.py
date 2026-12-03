import sqlite3
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime

from shenban.product.access import ProductAccess
from shenban.product.audits.models import AuditDetail, AuditView, PermissionChange
from shenban.product.audits.service import audit_from_row
from shenban.product.database import connect
from shenban.product.errors import ApiModel, ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.organizations.access import OrganizationAccess
from shenban.product.organizations.mutations.models import MemberPermissions
from shenban.product.organizations.mutations.suspension import MemberSuspendedEvent, read_suspension_event


class CommittedPermissions(ApiModel):
    operation_id: UUID
    org_id: UUID
    member_org_id: UUID
    membership_id: UUID
    status: Literal["completed"]
    updated_at: AwareDatetime
    permissions: MemberPermissions


def unavailable() -> ProductError:
    return ProductError(503, "SERVICE_UNAVAILABLE", "权限变更历史暂时无法核对，请联系维护人员")


def changed_fields(before: MemberPermissions, after: MemberPermissions) -> tuple[str, ...]:
    return tuple(
        field
        for field, changed in (
            ("role", before.role != after.role),
            ("resources", set(before.resource_ids) != set(after.resource_ids)),
            ("actions", set(before.actions) != set(after.actions)),
            ("expiresAt", before.expires_at != after.expires_at),
            ("status", before.status != after.status),
        )
        if changed
    )


def permission_change(connection: sqlite3.Connection, event: AuditView) -> PermissionChange:
    if (
        event.resource_type != "membership"
        or event.child_id is not None
        or event.result != "success"
        or event.purpose is not None
    ):
        raise unavailable()
    rows = connection.execute(
        "SELECT h.*, p.membership_id AS operation_member, p.created_at AS operation_time, "
        "p.data_origin AS operation_origin, o.data_origin AS organization_origin, "
        "json_object('operationId', json_extract(p.result_json, '$.operationId'), "
        "'orgId', json_extract(p.result_json, '$.orgId'), "
        "'memberOrgId', json_extract(p.result_json, '$.result.orgId'), "
        "'membershipId', json_extract(p.result_json, '$.result.membershipId'), "
        "'status', json_extract(p.result_json, '$.status'), "
        "'updatedAt', json_extract(p.result_json, '$.result.updatedAt'), "
        "'permissions', json_object('role', json_extract(p.result_json, '$.result.role'), "
        "'resourceIds', json_extract(p.result_json, '$.result.resources'), "
        "'actions', json_extract(p.result_json, '$.result.actions'), "
        "'expiresAt', json_extract(p.result_json, '$.result.expiresAt'), "
        "'status', json_extract(p.result_json, '$.result.status'), "
        "'revision', json_extract(p.result_json, '$.result.revision'))) AS committed_permissions "
        "FROM product_member_permission_history h "
        "JOIN product_member_mutation_operations p "
        "ON p.actor_id = h.actor_id AND p.org_id = h.org_id AND p.operation_id = h.operation_id "
        "JOIN product_organizations o ON o.org_id = h.org_id "
        "WHERE h.org_id = ? AND h.actor_id = ? AND h.membership_id = ? AND h.request_id = ? LIMIT 2",
        (event.org_id, event.actor_id, event.resource_id, event.request_id),
    ).fetchall()
    if len(rows) != 1:
        raise unavailable()
    row = rows[0]
    before = MemberPermissions.model_validate_json(row["before_json"])
    after = MemberPermissions.model_validate_json(row["after_json"])
    committed = CommittedPermissions.model_validate_json(row["committed_permissions"])
    fields = changed_fields(before, after)
    policy_version = row["policy_version"]
    if (
        str(committed.operation_id) != row["operation_id"]
        or str(committed.org_id) != event.org_id
        or str(committed.member_org_id) != event.org_id
        or str(committed.membership_id) != event.resource_id
        or row["operation_member"] != event.resource_id
        or committed.permissions != after
        or after.revision != before.revision + 1
        or after.revision != event.diff.revision
        or not fields
        or set(fields) != set(event.diff.fields)
        or len(event.diff.fields) != len(fields)
        or row["created_at"] != event.server_time.timestamp()
        or row["operation_time"] != row["created_at"]
        or committed.updated_at != event.server_time
        or row["operation_origin"] != row["organization_origin"]
        or (policy_version is not None and (not isinstance(policy_version, str) or not policy_version.strip()))
    ):
        raise unavailable()
    suspension_event = None
    if before.status != "suspended" and after.status == "suspended":
        suspension_event = read_suspension_event(
            connection,
            event.resource_id,
            after.revision,
            MemberSuspendedEvent(org_id=committed.org_id, operation_id=committed.operation_id),
            event.server_time,
        )
    return PermissionChange(
        operation_id=str(committed.operation_id),
        membership_id=event.resource_id,
        before=before,
        after=after,
        policy_version=policy_version,
        suspension_event_id=suspension_event,
    )


class AuditDetails:
    def __init__(self, access: ProductAccess) -> None:
        self.settings, self.clock = access.settings, access.clock
        self.authority = OrganizationAccess(access.identities)

    def read(self, session: ActiveSession, org_id: str, audit_id: str) -> AuditDetail:
        try:
            with connect(self.settings) as connection:
                connection.row_factory = sqlite3.Row
                connection.execute("BEGIN")
                now = self.clock()
                self.authority.require(connection, session, now, "audit.read", org_id)
                self.authority.require(connection, session, now, "members.read", org_id)
                row = connection.execute(
                    "SELECT a.*, o.data_origin AS organization_origin FROM product_audit_events a "
                    "JOIN product_organizations o ON o.org_id = a.org_id WHERE a.org_id = ? AND a.audit_id = ?",
                    (org_id, audit_id),
                ).fetchone()
                if row is None or row["organization_origin"] not in ("synthetic", "real"):
                    raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前机构可读取的审计事件")
                if row["organization_origin"] == "synthetic" and not self.settings.allow_synthetic_data:
                    raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前机构可读取的审计事件")
                event = audit_from_row(row)
                change = permission_change(connection, event) if event.action == "membership.updated" else None
                return AuditDetail(event=event, permission_change=change)
        except (sqlite3.Error, ValueError, TypeError, OverflowError, OSError):
            raise unavailable() from None
