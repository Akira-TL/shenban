import hashlib
from datetime import datetime
from uuid import UUID, uuid4

from pydantic import TypeAdapter

from shenban.product.audit_schema import AuditDiff
from shenban.product.database import Clock, ProductSettings, connect, utc_now
from shenban.product.errors import ProductError
from shenban.product.identity.models import MembershipView, Role
from shenban.product.identity.store import IdentityStore
from shenban.product.organizations.models import BootstrapRequest, BootstrapResult, OrganizationView

ADMIN_ACTIONS = ("members.read", "members.invite", "members.update", "audit.read")


def bootstrap_synthetic_organization(
    settings: ProductSettings,
    name: str,
    administrator_id: str,
    expires_at: datetime,
    operation_id: UUID,
    *,
    clock: Clock = utc_now,
) -> BootstrapResult:
    request = BootstrapRequest(
        name=name, administrator_id=UUID(administrator_id), expires_at=expires_at, operation_id=operation_id
    )
    if not settings.allow_synthetic_data:
        raise ValueError("请先明确启用虚构资料测试模式")
    identities = IdentityStore(settings)
    actor_id = str(request.administrator_id)
    request_digest = hashlib.sha256(request.model_dump_json(by_alias=True).encode()).hexdigest()
    with connect(settings) as connection:
        connection.execute("BEGIN IMMEDIATE")
        now = clock()
        identity = identities.identity(connection, actor_id, now=now)
        if identity.identity_provider != "local_research" or Role.ADMIN not in identity.roles:
            raise ProductError(403, "GRANT_DENIED", "初始测试管理员须为有效的本机受控管理员账号")
        cached = connection.execute(
            "SELECT request_digest, result_json FROM product_organization_bootstraps "
            "WHERE actor_id = ? AND operation_id = ?",
            (actor_id, str(operation_id)),
        ).fetchone()
        if cached is not None:
            if cached[0] != request_digest:
                raise ProductError(409, "IDEMPOTENCY_MISMATCH", "原操作标识已用于不同的机构初始化内容")
            return BootstrapResult.model_validate_json(cached[1])
        if request.expires_at <= now:
            raise ValueError("初始管理员有效期必须晚于当前时刻")
        org_id = str(uuid4())
        organization = OrganizationView(
            org_id=org_id,
            name=request.name,
            status="active",
            data_origin="synthetic",
            revision=1,
            created_at=now,
            updated_at=now,
            created_by=actor_id,
        )
        membership = MembershipView(
            membership_id=str(uuid4()),
            user_id=actor_id,
            org_id=org_id,
            role=Role.ADMIN,
            resources=(org_id,),
            actions=ADMIN_ACTIONS,
            status="active",
            expires_at=request.expires_at,
            revision=1,
        )
        connection.execute(
            "INSERT INTO product_organizations "
            "(org_id, name, status, data_origin, revision, created_at, updated_at, created_by) "
            "VALUES (?, ?, 'active', 'synthetic', 1, ?, ?, ?)",
            (org_id, organization.name, now.timestamp(), now.timestamp(), actor_id),
        )
        lists = TypeAdapter(tuple[str, ...])
        connection.execute(
            "INSERT INTO product_memberships "
            "(membership_id, user_id, org_id, role, resources_json, actions_json, status, expires_at, revision, "
            "created_at, updated_at, created_by, activated_at, activation_kind, activation_ref) "
            "VALUES (?, ?, ?, 'admin', ?, ?, 'active', ?, 1, ?, ?, ?, ?, 'initial_admin', ?)",
            (
                membership.membership_id,
                actor_id,
                org_id,
                lists.dump_json(membership.resources).decode(),
                lists.dump_json(membership.actions).decode(),
                membership.expires_at.timestamp(),
                now.timestamp(),
                now.timestamp(),
                actor_id,
                now.timestamp(),
                str(operation_id),
            ),
        )
        result = BootstrapResult(operation_id=operation_id, organization=organization, membership=membership)
        for resource_type, resource_id, action, fields in (
            ("organization", org_id, "organization.created", ("name", "status", "dataOrigin")),
            (
                "membership",
                membership.membership_id,
                "membership.initialized",
                ("userId", "orgId", "role", "resources", "actions", "status", "expiresAt"),
            ),
        ):
            connection.execute(
                "INSERT INTO product_audit_events "
                "(audit_id, actor_id, org_id, child_id, resource_type, resource_id, action, diff, purpose, "
                "request_id, server_time, result) VALUES (?, ?, ?, NULL, ?, ?, ?, ?, NULL, ?, ?, 'success')",
                (
                    str(uuid4()),
                    actor_id,
                    org_id,
                    resource_type,
                    resource_id,
                    action,
                    AuditDiff(fields=fields, revision=1).model_dump_json(by_alias=True),
                    str(operation_id),
                    now.timestamp(),
                ),
            )
        connection.execute(
            "INSERT INTO product_organization_bootstraps "
            "(actor_id, operation_id, request_digest, result_json, created_at) VALUES (?, ?, ?, ?, ?)",
            (actor_id, str(operation_id), request_digest, result.model_dump_json(by_alias=True), now.timestamp()),
        )
    return result
