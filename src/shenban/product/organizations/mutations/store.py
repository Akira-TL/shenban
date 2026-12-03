import sqlite3
from datetime import UTC, datetime

from pydantic import TypeAdapter, ValidationError

from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError
from shenban.product.ops_monitoring.export_retention import invalidate_member_logs
from shenban.product.organizations.invitations.models import DataOrigin
from shenban.product.organizations.invitations.store import audit
from shenban.product.organizations.members.models import MemberStatus, MemberView
from shenban.product.organizations.mutations.models import MemberMutationOperation, MemberRecord, MutationPlan
from shenban.product.organizations.mutations.policy import require_activation
from shenban.product.organizations.mutations.suspension import record_suspension
from shenban.product.organizations.roster import STATUS_SQL, membership_from_row
from shenban.product.report_exports.revocation import invalidate_member_reports

STORED_STATUSES: dict[str, MemberStatus] = {
    "invited": "invited",
    "active": "active",
    "suspended": "suspended",
    "expired": "expired",
}
DATA_ORIGINS: dict[str, DataOrigin] = {"synthetic": "synthetic", "real": "real"}


def read_member(connection: sqlite3.Connection, org_id: str, membership_id: str, now: datetime) -> MemberRecord:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute(
        "SELECT m.*, u.display_name, u.status AS user_status, u.identity_provider, u.identity_subject, "
        "o.data_origin, o.status AS organization_status, o.revision AS organization_revision, "
        + STATUS_SQL
        + " AS effective_status FROM product_memberships m "
        "JOIN identity_users u ON u.user_id = m.user_id JOIN product_organizations o ON o.org_id = m.org_id "
        "WHERE m.org_id = ? AND m.membership_id = ?",
        (now.timestamp(), org_id, membership_id),
    ).fetchone()
    if row is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前机构可读取的成员")
    stored_status = STORED_STATUSES.get(str(row["status"]))
    data_origin = DATA_ORIGINS.get(str(row["data_origin"]))
    if stored_status is None or data_origin is None:
        raise ProductError(503, "SERVICE_UNAVAILABLE", "成员状态或机构来源需要核对，请联系管理员")
    view = MemberView(
        **membership_from_row(row).model_dump(),
        display_name=row["display_name"],
        created_at=datetime.fromtimestamp(row["created_at"], UTC),
        updated_at=datetime.fromtimestamp(row["updated_at"], UTC),
        created_by=row["created_by"],
    )
    return MemberRecord(
        view=view,
        stored_status=stored_status,
        activated_at=datetime.fromtimestamp(row["activated_at"], UTC) if row["activated_at"] is not None else None,
        activation_kind=row["activation_kind"],
        activation_ref=row["activation_ref"],
        user_status=row["user_status"],
        identity_provider=row["identity_provider"],
        identity_subject=row["identity_subject"],
        data_origin=data_origin,
        organization_status=row["organization_status"],
        organization_revision=int(row["organization_revision"]),
    )


def require_invitation_store(connection: sqlite3.Connection) -> None:
    tables = {str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if not {"product_member_invitations", "product_invitation_acceptance_evidence"} <= tables:
        raise ProductError(503, "SERVICE_UNAVAILABLE", "机构邀请存储尚未就绪，请联系管理员")


def origin_allowed(settings: ProductSettings, origin: str) -> None:
    if origin not in ("synthetic", "real") or (origin == "synthetic" and not settings.allow_synthetic_data):
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前账号可读取的成员操作")


def has_verified_activation(connection: sqlite3.Connection, org_id: str, membership_id: str, now: datetime) -> bool:
    try:
        member = read_member(connection, org_id, membership_id, now)
        if (member.data_origin == "synthetic") != (member.identity_provider == "local_research"):
            return False
        require_activation(connection, member, now)
    except ValidationError:
        return False
    except ProductError as error:
        if error.status != 409 or error.code != "STATE_TRANSITION_INVALID":
            raise
        return False
    return True


def stored_operation(
    connection: sqlite3.Connection,
    settings: ProductSettings,
    actor_id: str,
    org_id: str,
    *,
    key_digest: str | None = None,
    operation_id: str | None = None,
    request_digest: str | None = None,
    membership_id: str | None = None,
) -> MemberMutationOperation | None:
    row = connection.execute(
        "SELECT p.request_digest, p.result_json, p.membership_id, p.data_origin, o.data_origin "
        "FROM product_member_mutation_operations p JOIN product_organizations o ON o.org_id = p.org_id "
        "JOIN product_memberships m ON m.membership_id = p.membership_id AND m.org_id = p.org_id "
        "WHERE p.actor_id = ? AND p.org_id = ? AND "
        "((? IS NOT NULL AND p.key_digest = ?) OR (? IS NOT NULL AND p.operation_id = ?))",
        (actor_id, org_id, key_digest, key_digest, operation_id, operation_id),
    ).fetchone()
    if row is None:
        return None
    origin_allowed(settings, str(row[4]))
    if row[3] != row[4]:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前账号可读取的成员操作")
    if (request_digest is not None and request_digest != row[0]) or (
        membership_id is not None and membership_id != row[2]
    ):
        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "原提交标识已用于不同的成员或修改内容")
    snapshot = MemberMutationOperation.model_validate_json(row[1])
    if snapshot.org_id != org_id or snapshot.result.org_id != org_id or snapshot.result.membership_id != row[2]:
        raise ProductError(503, "SERVICE_UNAVAILABLE", "成员操作回执需要核对，请联系管理员")
    return snapshot


def protect_administrator(connection: sqlite3.Connection, org_id: str, now: datetime) -> None:
    rows = connection.execute(
        "SELECT m.membership_id FROM product_memberships m JOIN identity_users u ON u.user_id = m.user_id "
        "WHERE m.org_id = ? AND u.status = 'active' AND m.status = 'active' AND m.expires_at > ? "
        "AND m.role = 'admin' AND EXISTS (SELECT 1 FROM json_each(m.resources_json) WHERE value = m.org_id) "
        "AND EXISTS (SELECT 1 FROM json_each(m.actions_json) WHERE value = 'members.update')",
        (org_id, now.timestamp()),
    ).fetchall()
    for row in rows:
        if has_verified_activation(connection, org_id, str(row[0]), now):
            return
    raise ProductError(409, "STATE_TRANSITION_INVALID", "机构必须保留至少一名当前可管理成员的管理员")


def revoke_pending(
    connection: sqlite3.Connection, actor_id: str, target: MemberRecord, request_id: str, now: datetime
) -> None:
    rows = connection.execute(
        "SELECT invitation_id, revision FROM product_member_invitations "
        "WHERE org_id = ? AND inviter_membership_id = ? AND status = 'invited'",
        (target.view.org_id, target.view.membership_id),
    ).fetchall()
    for invitation_id, revision in rows:
        connection.execute(
            "UPDATE product_member_invitations SET status = 'revoked', revision = revision + 1, updated_at = ? "
            "WHERE invitation_id = ? AND org_id = ? AND inviter_membership_id = ? AND status = 'invited'",
            (now.timestamp(), invitation_id, target.view.org_id, target.view.membership_id),
        )
        audit(
            connection,
            actor_id,
            target.view.org_id,
            str(invitation_id),
            "member_invitation.revoked",
            ("status",),
            int(revision) + 1,
            request_id,
            now,
        )


def apply_mutation(
    connection: sqlite3.Connection,
    target: MemberRecord,
    plan: MutationPlan,
    actor_id: str,
    operation_id: str,
    key_digest: str,
    request_digest: str,
    request_id: str,
    now: datetime,
    policy_version: str | None,
) -> MemberMutationOperation:
    lists = TypeAdapter(tuple[str, ...])
    after = plan.after
    changed = connection.execute(
        "UPDATE product_memberships SET role = ?, resources_json = ?, actions_json = ?, expires_at = ?, "
        "status = ?, revision = revision + 1, updated_at = ? WHERE membership_id = ? AND org_id = ? AND revision = ?",
        (
            after.role,
            lists.dump_json(tuple(str(value) for value in after.resource_ids)).decode(),
            lists.dump_json(after.actions).decode(),
            after.expires_at.timestamp(),
            after.status,
            now.timestamp(),
            target.view.membership_id,
            target.view.org_id,
            plan.before.revision,
        ),
    )
    if changed.rowcount != 1:
        raise ProductError(409, "REVISION_CONFLICT", "成员版本已有变化，请重新读取")
    protect_administrator(connection, target.view.org_id, now)
    invalidate_member_reports(connection, target.view.org_id, target.view.membership_id, target.view.user_id)
    suspended = after.status == "suspended" and plan.before.status != "suspended"
    if suspended:
        connection.execute(
            "UPDATE identity_sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
            (now.timestamp(), target.view.user_id),
        )
        connection.execute(
            "UPDATE identity_credentials SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
            (now.timestamp(), target.view.user_id),
        )
        invalidate_member_logs(connection, target.view.org_id, target.view.user_id, now)
    revoke_pending(connection, actor_id, target, request_id, now)
    result = MemberMutationOperation(
        operation_id=operation_id,
        org_id=target.view.org_id,
        result=read_member(connection, target.view.org_id, target.view.membership_id, now).view,
    )
    audit(
        connection,
        actor_id,
        target.view.org_id,
        target.view.membership_id,
        "membership.updated",
        plan.fields,
        result.result.revision,
        request_id,
        now,
        resource_type="membership",
    )
    connection.execute(
        "INSERT INTO product_member_mutation_operations "
        "(actor_id, org_id, membership_id, operation_id, key_digest, request_digest, "
        "data_origin, result_json, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            actor_id,
            target.view.org_id,
            target.view.membership_id,
            operation_id,
            key_digest,
            request_digest,
            target.data_origin,
            result.model_dump_json(by_alias=True),
            now.timestamp(),
        ),
    )
    connection.execute(
        "INSERT INTO product_member_permission_history "
        "(actor_id, org_id, operation_id, membership_id, before_json, after_json, "
        "policy_version, request_id, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            actor_id,
            target.view.org_id,
            operation_id,
            target.view.membership_id,
            plan.before.model_dump_json(by_alias=True),
            after.model_dump_json(by_alias=True),
            policy_version,
            request_id,
            now.timestamp(),
        ),
    )
    if suspended:
        record_suspension(connection, result, now)
    return result
