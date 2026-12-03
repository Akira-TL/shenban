import sqlite3
from datetime import datetime
from uuid import UUID, uuid4

from shenban.product.audit_schema import AuditDiff
from shenban.product.database import Clock, ProductSettings, connect, utc_now
from shenban.product.errors import ProductError
from shenban.product.identity.models import Role
from shenban.product.identity.store import IdentityStore, secret_digest
from shenban.product.organizations.fixtures.models import (
    OPS_DEMO_ORGANIZATION,
    SyntheticMemberPolicyRequest,
    SyntheticPolicyInstallation,
    SyntheticPolicySnapshot,
    fixture_policy,
)
from shenban.product.organizations.fixtures.store import (
    current_snapshot,
    history_snapshot,
    initialize_fixture_schema,
    operation_snapshot,
    unavailable,
)
from shenban.product.organizations.mutations.policy import require_activation
from shenban.product.organizations.mutations.store import read_member


def require_installer(
    connection: sqlite3.Connection, identities: IdentityStore, actor_id: UUID, org_id: UUID, now: datetime
) -> None:
    identity = identities.identity(connection, str(actor_id), now=now)
    member = next((value for value in identity.memberships if value.org_id == str(org_id)), None)
    if (
        identity.identity_provider != "local_research"
        or member is None
        or member.role != Role.ADMIN
        or member.status != "active"
        or str(org_id) not in member.resources
        or "members.update" not in member.actions
    ):
        raise ProductError(403, "GRANT_DENIED", "安装者须为当前机构有效且有成员管理权的本机已接受管理员")
    record = read_member(connection, str(org_id), member.membership_id, now)
    if record.data_origin != "synthetic" or record.activation_kind != "accepted_invitation":
        raise ProductError(403, "GRANT_DENIED", "仅允许通过机构邀请接受的管理员为合成机构安装测试政策")
    require_activation(connection, record, now)


def fixture_access(settings: ProductSettings) -> IdentityStore:
    if not settings.allow_synthetic_data:
        raise ProductError(403, "GRANT_DENIED", "必须显式启用合成资料测试模式")
    identities = IdentityStore(settings)
    initialize_fixture_schema(settings)
    return identities


def install_synthetic_member_policy(
    settings: ProductSettings, request: SyntheticMemberPolicyRequest, *, clock: Clock = utc_now
) -> SyntheticPolicySnapshot:
    request = SyntheticMemberPolicyRequest.model_validate(request)
    identities = fixture_access(settings)
    try:
        with connect(settings) as connection:
            connection.execute("BEGIN IMMEDIATE")
            now = clock()
            require_installer(connection, identities, request.actor_id, request.org_id, now)
            if (
                request.readonly_operations
                and connection.execute(
                    "SELECT 1 FROM product_organizations WHERE org_id=? AND name=? AND data_origin='synthetic'",
                    (str(request.org_id), OPS_DEMO_ORGANIZATION),
                ).fetchone()
                is None
            ):
                raise ProductError(403, "GRANT_DENIED", "运营只读演示政策只允许装入专用的合成运营演示机构")
            cached = operation_snapshot(connection, str(request.operation_id))
            if cached is not None:
                if cached.request != request:
                    raise ProductError(409, "IDEMPOTENCY_MISMATCH", "原操作标识已用于不同的政策安装内容")
                return cached
            previous = current_snapshot(connection, str(request.org_id))
            revision = previous.installation.revision if previous is not None else 0
            if revision != request.expected_revision:
                raise ProductError(409, "REVISION_CONFLICT", "合成机构政策版本已有变化", current_revision=revision)
            policy = fixture_policy(request)
            snapshot = SyntheticPolicySnapshot(
                installation=SyntheticPolicyInstallation(
                    actor_id=request.actor_id,
                    org_id=request.org_id,
                    operation_id=request.operation_id,
                    revision=revision + 1,
                    policy_version=policy.policy_version or "",
                    installed_at=now,
                ),
                request=request,
                policy=policy,
            )
            connection.execute(
                "INSERT INTO product_synthetic_member_policy_history "
                "(org_id, revision, actor_id, operation_id, policy_version, request_digest, request_json, "
                "policy_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(request.org_id),
                    revision + 1,
                    str(request.actor_id),
                    str(request.operation_id),
                    policy.policy_version,
                    secret_digest(request.model_dump_json(by_alias=True)),
                    request.model_dump_json(by_alias=True),
                    policy.model_dump_json(by_alias=True),
                    now.timestamp(),
                ),
            )
            if revision == 0:
                connection.execute(
                    "INSERT INTO product_synthetic_member_policy_current VALUES (?, ?)", (str(request.org_id), 1)
                )
            else:
                changed = connection.execute(
                    "UPDATE product_synthetic_member_policy_current SET revision = ? WHERE org_id = ? AND revision = ?",
                    (revision + 1, str(request.org_id), revision),
                )
                if changed.rowcount != 1:
                    raise ProductError(409, "REVISION_CONFLICT", "合成机构政策版本已有变化")
            connection.execute(
                "INSERT INTO product_audit_events "
                "(audit_id, actor_id, org_id, child_id, resource_type, resource_id, action, diff, purpose, "
                "request_id, server_time, result) VALUES (?, ?, ?, NULL, 'member_policy', ?, "
                "'synthetic_member_policy.installed', ?, NULL, ?, ?, 'success')",
                (
                    str(uuid4()),
                    str(request.actor_id),
                    str(request.org_id),
                    str(request.org_id),
                    AuditDiff(fields=("policyVersion", "rules"), revision=revision + 1).model_dump_json(by_alias=True),
                    str(request.operation_id),
                    now.timestamp(),
                ),
            )
            return snapshot
    except sqlite3.IntegrityError:
        raise ProductError(409, "STATE_TRANSITION_INVALID", "合成政策版本或操作标识冲突，请读取当前记录") from None
    except sqlite3.Error:
        raise unavailable() from None


def read_synthetic_member_policy(
    settings: ProductSettings,
    actor_id: UUID,
    org_id: UUID,
    *,
    revision: int | None = None,
    clock: Clock = utc_now,
) -> SyntheticPolicySnapshot | None:
    if revision is not None and (isinstance(revision, bool) or not isinstance(revision, int) or revision < 1):
        raise ValueError("历史版本须为正整数")
    identities = fixture_access(settings)
    try:
        with connect(settings) as connection:
            connection.execute("BEGIN")
            require_installer(connection, identities, actor_id, org_id, clock())
            if revision is None:
                return current_snapshot(connection, str(org_id))
            snapshot = history_snapshot(connection, str(org_id), revision)
            if snapshot is None:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前机构可读取的合成政策版本")
            return snapshot
    except sqlite3.Error:
        raise unavailable() from None
