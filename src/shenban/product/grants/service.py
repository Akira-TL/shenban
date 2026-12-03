import hashlib
import sqlite3
from datetime import datetime
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from shenban.product.database import Clock, ProductSettings, connect
from shenban.product.errors import FieldError, ProductError
from shenban.product.grants.consents import bind_consents, current_consents
from shenban.product.grants.models import (
    GrantConfiguration,
    GrantContext,
    GrantManagementContext,
    GrantOperation,
    GrantRecord,
    GrantView,
    SaveGrant,
    SubjectType,
)
from shenban.product.grants.ownership import GrantOwner, require_owner, require_record_owner
from shenban.product.grants.paging import GrantCursor, GrantPage, decode_cursor
from shenban.product.grants.policy import GrantAuthority
from shenban.product.grants.projection import project
from shenban.product.grants.recovery import remember_revocation
from shenban.product.grants.schema import SCHEMA
from shenban.product.grants.store import expire, load_record, operation, persist
from shenban.product.identity.models import ActiveSession
from shenban.product.recovery.ledger import deletion_transaction
from shenban.product.report_exports.revocation import invalidate_grant


def narrowed(before: GrantConfiguration | None, after: GrantConfiguration) -> GrantConfiguration | None:
    if before is None or before.org_id != after.org_id or before.consent_id != after.consent_id:
        return None
    scopes = tuple(scope for scope in before.scopes if scope in after.scopes)
    consents = tuple(item for item in before.purpose_consents if item in after.purpose_consents)
    purposes = tuple(item.purpose for item in consents)
    if not scopes or "service" not in purposes:
        return None
    return GrantConfiguration(
        scopes=scopes,
        purposes=purposes,
        consent_id=before.consent_id,
        purpose_consents=consents,
        expires_at=min(before.expires_at, after.expires_at),
        org_id=before.org_id,
    )


class GrantService:
    def __init__(self, settings: ProductSettings, clock: Clock) -> None:
        self.settings, self.clock = settings, clock
        self.authority = GrantAuthority(settings, clock)
        self.identities = self.authority.identities
        with connect(settings) as connection:
            connection.executescript(SCHEMA)

    def owner(self, connection: sqlite3.Connection, session: ActiveSession, child_id: str) -> GrantOwner:
        return require_owner(connection, self.settings, self.identities, session, child_id, self.clock())

    def management_context(self, session: ActiveSession, child_id: str) -> GrantManagementContext:
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            owner = self.owner(connection, session, child_id)
            family = connection.execute(
                "SELECT f.timezone FROM product_families f "
                "JOIN product_children c ON c.owner_family_id = f.family_id WHERE c.child_id = ?",
                (owner.child_id,),
            ).fetchone()
            timezone: object = family[0] if family is not None else None
            if not isinstance(timezone, str):
                raise ProductError(503, "SERVICE_UNAVAILABLE", "家庭时区尚未就绪，请先核对家庭资料")
            try:
                ZoneInfo(timezone)
            except (ZoneInfoNotFoundError, ValueError):
                raise ProductError(503, "SERVICE_UNAVAILABLE", "家庭时区尚未就绪，请先核对家庭资料") from None
            return GrantManagementContext(
                child_id=owner.child_id,
                guardian_id=owner.identity.user_id,
                relationship_id=owner.relationship_id,
                relationship_revision=owner.relationship_revision,
                relationship_role="primary",
                relationship_verified=True,
                timezone=timezone,
                data_origin=owner.data_origin,
            )

    def context(
        self,
        session: ActiveSession,
        child_id: str,
        subject_type: SubjectType,
        subject_id: str,
        org_id: str | None,
    ) -> GrantContext:
        with connect(self.settings) as connection:
            connection.execute("BEGIN IMMEDIATE")
            owner = self.owner(connection, session, child_id)
            policy = self.authority.context(connection, owner, subject_type, subject_id, org_id)
            current = load_record(connection, child_id, subject_type, subject_id)
            value = None
            if current is not None:
                current = expire(connection, current, self.clock())
                value = project(connection, self.authority, owner, current, self.clock())
            return GrantContext(policy=policy, current_grant=value)

    def get(self, session: ActiveSession, child_id: str, subject_type: SubjectType, subject_id: str) -> GrantView:
        with connect(self.settings) as connection:
            connection.execute("BEGIN IMMEDIATE")
            owner = self.owner(connection, session, child_id)
            current = load_record(connection, child_id, subject_type, subject_id)
            if current is None:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "这个对象尚未保存授权配置")
            current = expire(connection, current, self.clock())
            return project(connection, self.authority, owner, current, self.clock())

    def list(
        self,
        session: ActiveSession,
        child_id: str,
        *,
        limit: int = 20,
        cursor: str | None = None,
    ) -> GrantPage:
        with connect(self.settings) as connection:
            connection.execute("BEGIN IMMEDIATE")
            owner = self.owner(connection, session, child_id)
            position = decode_cursor(cursor, owner.identity.user_id, child_id)
            timestamp = position.created_at.timestamp() if position is not None else None
            grant_id = str(position.grant_id) if position is not None else None
            rows = connection.execute(
                "SELECT subject_type, subject_id FROM product_grants WHERE child_id = ? "
                "AND (? IS NULL OR created_at < ? OR (created_at = ? AND grant_id < ?)) "
                "ORDER BY created_at DESC, grant_id DESC LIMIT ?",
                (child_id, timestamp, timestamp, timestamp, grant_id, limit + 1),
            ).fetchall()
            result: list[GrantView] = []
            for row in rows[:limit]:
                current = load_record(connection, child_id, row[0], row[1])
                if current is not None:
                    current = expire(connection, current, self.clock())
                    result.append(project(connection, self.authority, owner, current, self.clock()))
            next_cursor = None
            if len(rows) > limit and result:
                last = result[-1]
                next_cursor = GrantCursor(
                    guardian_id=UUID(owner.identity.user_id),
                    child_id=UUID(child_id),
                    created_at=last.created_at,
                    grant_id=UUID(last.grant_id),
                ).encode()
            return GrantPage(tuple(result), next_cursor)

    def configuration(
        self,
        connection: sqlite3.Connection,
        owner: GrantOwner,
        body: SaveGrant,
        org_id: str,
        now: datetime,
    ) -> GrantConfiguration:
        if body.expires_at <= now:
            raise ProductError(
                422,
                "VALIDATION_FAILED",
                "授权截止时间必须晚于当前时刻",
                (FieldError(field="expiresAt", code="INVALID_FIELD", message="请选择未来的有效期"),),
            )
        bindings = bind_consents(
            current_consents(connection, owner.identity.user_id, owner.child_id, owner.data_origin, now),
            body.purposes,
            str(body.consent_id),
        )
        return GrantConfiguration(
            scopes=body.scopes,
            purposes=body.purposes,
            consent_id=str(body.consent_id),
            purpose_consents=bindings,
            expires_at=body.expires_at,
            org_id=org_id,
        )

    def save(
        self,
        session: ActiveSession,
        child_id: str,
        subject_id: str,
        body: SaveGrant,
        idempotency_key: str | None,
        request_id: str,
    ) -> GrantOperation:
        try:
            operation_id = str(UUID(idempotency_key or ""))
        except ValueError:
            raise ProductError(422, "VALIDATION_FAILED", "请提供本次授权操作的稳定提交标识") from None
        key_digest = hashlib.sha256(operation_id.encode()).hexdigest()
        exclude = None if body.confirm_assessment_write else {"confirm_assessment_write"}
        request_digest = hashlib.sha256(body.model_dump_json(by_alias=True, exclude=exclude).encode()).hexdigest()
        with deletion_transaction(self.settings, unavailable_message="暂时无法保存对象授权，请稍后重试") as connection:
            owner = self.owner(connection, session, child_id)
            cached = operation(
                connection,
                owner.identity.user_id,
                child_id,
                subject_type=body.subject_type,
                subject_id=subject_id,
                key_digest=key_digest,
                request_digest=request_digest,
            )
            if cached is not None:
                return cached
            previous = load_record(connection, child_id, body.subject_type, subject_id)
            if previous is not None:
                require_record_owner(owner, previous)
                previous = expire(connection, previous, self.clock())
            revision = previous.revision if previous is not None else 0
            if body.expected_revision != revision:
                raise ProductError(
                    409, "REVISION_CONFLICT", "对象授权已有变化，请保留草稿并重新读取", current_revision=revision
                )
            now = self.clock()
            if body.status == "revoked":
                if previous is None or previous.status in ("revoked", "expired"):
                    raise ProductError(409, "STATE_TRANSITION_INVALID", "当前对象没有可撤回的授权")
                after = previous.model_copy(
                    update={
                        "authorization": None,
                        "status": "revoked",
                        "revision": revision + 1,
                        "grant_version": previous.grant_version + 1,
                        "updated_at": now,
                    }
                )
            else:
                policy = self.authority.context(
                    connection, owner, body.subject_type, subject_id, str(body.org_id) if body.org_id else None
                )
                self.authority.allow(policy, body.scopes, body.purposes)
                owner = self.owner(connection, session, child_id)
                now = self.clock()
                configuration = self.configuration(connection, owner, body, policy.subject.org_id, now)
                authorization = narrowed(previous.authorization if previous is not None else None, configuration)
                if body.status == "active":
                    if (
                        previous is None
                        or previous.status not in ("configured", "active")
                        or configuration != previous.configuration
                        or policy.policy_version != previous.policy.policy_version
                    ):
                        raise ProductError(409, "STATE_TRANSITION_INVALID", "请先保存当前对象的配置，再单独确认启用")
                    if "plan.write" in configuration.scopes and not body.confirm_plan_write:
                        raise ProductError(422, "VALIDATION_FAILED", "计划修改权限需要单独明确确认")
                    if "assessment.write" in configuration.scopes and not body.confirm_assessment_write:
                        raise ProductError(422, "VALIDATION_FAILED", "评估任务权限需要单独明确确认")
                    authorization = configuration
                after = GrantRecord(
                    grant_id=previous.grant_id if previous is not None else str(uuid4()),
                    child_id=child_id,
                    guardian_id=owner.identity.user_id,
                    relationship_id=owner.relationship_id,
                    subject_type=body.subject_type,
                    subject_id=subject_id,
                    configuration=configuration,
                    authorization=authorization,
                    subject=policy.subject,
                    policy=policy,
                    status="active" if authorization is not None else "configured",
                    revision=revision + 1,
                    grant_version=(previous.grant_version + 1) if previous is not None else 1,
                    created_at=previous.created_at if previous is not None else now,
                    updated_at=now,
                    data_origin=owner.data_origin,
                )
            persist(
                connection, previous, after, owner.identity.user_id, operation_id, request_id, f"grant.{body.status}"
            )
            if previous is not None and previous.grant_version != after.grant_version:
                invalidate_grant(connection, child_id, previous.grant_id)
            if after.status == "revoked":
                remember_revocation(connection, after)
            result = GrantOperation(
                operation_id=operation_id,
                child_id=child_id,
                result=project(connection, self.authority, owner, after, self.clock()),
            )
            connection.execute(
                "INSERT INTO product_grant_operations "
                "(operation_id, actor_id, child_id, subject_type, subject_id, key_digest, request_digest, "
                "result_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    operation_id,
                    owner.identity.user_id,
                    child_id,
                    body.subject_type,
                    subject_id,
                    key_digest,
                    request_digest,
                    result.model_dump_json(by_alias=True),
                    now.timestamp(),
                ),
            )
            return result

    def operation(
        self,
        session: ActiveSession,
        child_id: str,
        operation_id: str,
        subject_type: SubjectType,
        subject_id: str,
    ) -> GrantOperation:
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            owner = self.owner(connection, session, child_id)
            result = operation(
                connection,
                owner.identity.user_id,
                child_id,
                operation_id=operation_id,
                subject_type=subject_type,
                subject_id=subject_id,
            )
            if result is None:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前监护人可查询的授权操作")
            return result
