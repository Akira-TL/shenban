import hashlib
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import uuid4

from pydantic import AwareDatetime

from shenban.product.audit_schema import SCHEMA as AUDIT_SCHEMA
from shenban.product.audit_schema import AuditDiff as AuditDiff
from shenban.product.avatars.store import AvatarStore
from shenban.product.children.models import (
    ChildView,
    ConsentPurpose,
    CreateChildRequest,
    OnboardingOperation,
    PrepareConsentRequest,
    PreparedConsentView,
    profile_digest,
)
from shenban.product.children.onboarding.policy import OnboardingAuthority, context_digest
from shenban.product.children.onboarding.validation import validate_profile
from shenban.product.children.store import ChildStore
from shenban.product.consents.current import migrate_current_consents, store_policy_snapshot
from shenban.product.consents.issuance.models import ConsentPolicy
from shenban.product.database import Clock, ProductSettings, connect, utc_now
from shenban.product.errors import ApiModel, FieldError, ProductError
from shenban.product.identity.models import ActiveSession, Role
from shenban.product.identity.store import IdentityStore

SCHEMA = """
CREATE TABLE IF NOT EXISTS onboarding_preparations (
    consent_id TEXT PRIMARY KEY,
    reserved_child_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    idempotency_key TEXT NOT NULL,
    prepare_hash TEXT NOT NULL,
    profile_digest TEXT NOT NULL,
    verification_ref TEXT NOT NULL,
    policy_version TEXT NOT NULL,
    policy_digest TEXT NOT NULL,
    model_improvement INTEGER NOT NULL,
    data_origin TEXT NOT NULL,
    prepared_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    child_id TEXT,
    completion_hash TEXT,
    UNIQUE(actor_id, operation_id),
    UNIQUE(actor_id, idempotency_key)
);
CREATE TABLE IF NOT EXISTS product_consents (
    consent_id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    guardian_id TEXT NOT NULL REFERENCES identity_users(user_id),
    purpose TEXT NOT NULL,
    policy_version TEXT NOT NULL,
    evidence_ref TEXT NOT NULL,
    granted_at REAL NOT NULL,
    expires_at REAL,
    revoked_at REAL,
    revision INTEGER NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    created_by TEXT NOT NULL REFERENCES identity_users(user_id),
    data_origin TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS used_child_verifications (
    provider TEXT NOT NULL,
    verification_ref TEXT NOT NULL,
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    PRIMARY KEY(provider, verification_ref)
);
"""
SCHEMA += AUDIT_SCHEMA


class Preparation(ApiModel):
    consent_id: str
    reserved_child_id: str
    operation_id: str
    actor_id: str
    idempotency_key: str
    prepare_hash: str
    profile_digest: str
    verification_ref: str
    policy_version: str
    policy_digest: str
    model_improvement: bool
    data_origin: str
    prepared_at: AwareDatetime
    expires_at: AwareDatetime
    child_id: str | None
    completion_hash: str | None


def require_key(key: str | None) -> str:
    if key is None or not key.strip() or len(key) > 128:
        raise ProductError(
            422,
            "VALIDATION_FAILED",
            "请提供有效的本次提交标识",
            (FieldError(field="Idempotency-Key", code="REQUIRED", message="缺少有效的幂等键"),),
        )
    return key


def conflict() -> ProductError:
    return ProductError(409, "IDEMPOTENCY_MISMATCH", "提交标识已用于不同内容，请保留原草稿并重新核对")


class RegistrationService:
    def __init__(self, settings: ProductSettings, clock: Clock = utc_now) -> None:
        self.settings = settings
        self.clock = clock
        self.authority = OnboardingAuthority(settings, clock)
        self.children = ChildStore(settings, clock)
        self.identities = IdentityStore(settings)
        with connect(settings) as connection:
            connection.executescript(SCHEMA)
            migrate_current_consents(connection, self.clock())
        self.avatars = AvatarStore(settings, clock)

    def preparation(self, actor_id: str, key: str) -> Preparation | None:
        with connect(self.settings) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                "SELECT * FROM onboarding_preparations WHERE actor_id = ? AND idempotency_key = ?", (actor_id, key)
            ).fetchone()
            if row is not None:
                self.require_completed_visible(connection, row["child_id"])
            return Preparation.model_validate(dict(row)) if row else None

    @staticmethod
    def require_completed_visible(connection: sqlite3.Connection, child_id: str | None) -> None:
        if (
            child_id is not None
            and not connection.execute(
                "SELECT 1 FROM product_children WHERE child_id=? AND status='active'", (child_id,)
            ).fetchone()
        ):
            raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可访问的建档操作")

    def view(self, record: Preparation) -> PreparedConsentView:
        if record.child_id is None and record.expires_at <= self.clock():
            raise ProductError(410, "RESOURCE_EXPIRED", "本次提交准备已过期，请重新核验并准备")
        return PreparedConsentView(
            consent_id=record.consent_id, operation_id=record.operation_id, expires_at=record.expires_at
        )

    def prepare(self, session: ActiveSession, body: PrepareConsentRequest, key: str | None) -> PreparedConsentView:
        identity = session.identity
        key = require_key(key)
        request_hash = hashlib.sha256(body.model_dump_json(by_alias=True).encode()).hexdigest()
        existing = self.preparation(identity.user_id, key)
        if existing is not None:
            if existing.prepare_hash != request_hash:
                raise conflict()
            return self.view(existing)
        if not body.service:
            raise ProductError(
                422,
                "VALIDATION_FAILED",
                "请先主动同意必要服务用途",
                (FieldError(field="service", code="CONSENT_REQUIRED", message="必要服务同意尚未勾选"),),
            )
        context = self.authority.context(identity)
        if not context.available or context.policy_version is None:
            raise ProductError(503, "SERVICE_UNAVAILABLE", context.reason or "当前没有获准的建档协议")
        if body.policy_version != context.policy_version:
            raise ProductError(409, "STATE_TRANSITION_INVALID", "协议版本已变化，请重新阅读并确认")
        now = self.clock()
        validate_profile(body.profile, context.rules, now)
        digest = profile_digest(body.profile)
        evidence = self.authority.verify(identity, body.verification_ref, digest, body.policy_version)
        if evidence.data_origin != context.data_origin:
            raise ProductError(403, "GRANT_DENIED", "验证用途与当前数据模式不一致")
        consent_id = str(uuid4())
        expires_at = min(evidence.expires_at, now + timedelta(minutes=10))
        try:
            with connect(self.settings) as connection:
                connection.execute("BEGIN IMMEDIATE")
                self.identities.assert_current(connection, session, self.clock(), Role.GUARDIAN)
                row = connection.execute(
                    "SELECT consent_id, prepare_hash, operation_id, expires_at, child_id "
                    "FROM onboarding_preparations WHERE actor_id = ? AND idempotency_key = ?",
                    (identity.user_id, key),
                ).fetchone()
                if row is not None:
                    self.require_completed_visible(connection, row[4])
                    if row[1] != request_hash:
                        raise conflict()
                    if row[4] is None and row[3] <= now.timestamp():
                        raise ProductError(410, "RESOURCE_EXPIRED", "本次提交准备已过期")
                    return PreparedConsentView(
                        consent_id=row[0], operation_id=row[2], expires_at=datetime.fromtimestamp(row[3], UTC)
                    )
                connection.execute(
                    "INSERT INTO onboarding_preparations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL)",
                    (
                        consent_id,
                        str(uuid4()),
                        str(body.operation_id),
                        identity.user_id,
                        key,
                        request_hash,
                        digest,
                        body.verification_ref,
                        body.policy_version,
                        context_digest(context),
                        int(body.model_improvement),
                        context.data_origin,
                        now.timestamp(),
                        expires_at.timestamp(),
                    ),
                )
        except sqlite3.IntegrityError:
            raise conflict() from None
        return PreparedConsentView(consent_id=consent_id, operation_id=str(body.operation_id), expires_at=expires_at)

    def operation(self, actor_id: str, operation_id: str) -> OnboardingOperation:
        with connect(self.settings) as connection:
            row = connection.execute(
                "SELECT child_id, expires_at FROM onboarding_preparations WHERE actor_id = ? AND operation_id = ?",
                (actor_id, operation_id),
            ).fetchone()
            if row is not None:
                self.require_completed_visible(connection, row[0])
        if row is None:
            raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可访问的建档操作")
        status: Literal["prepared", "completed", "expired"] = (
            "completed" if row[0] is not None else "expired" if row[1] <= self.clock().timestamp() else "prepared"
        )
        return OnboardingOperation(operation_id=operation_id, status=status, child_id=row[0])

    def create(self, session: ActiveSession, body: CreateChildRequest, key: str | None, request_id: str) -> ChildView:
        key = require_key(key)
        identity = session.identity
        previous = self.preparation(identity.user_id, key)
        if previous is None:
            raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前账号可用的提交准备")
        request_hash = hashlib.sha256(body.model_dump_json(by_alias=True).encode()).hexdigest()
        if previous.consent_id != body.consent_id:
            raise conflict()
        if previous.child_id is not None:
            if previous.completion_hash != request_hash:
                raise conflict()
            return self.children.get(identity.user_id, previous.child_id)
        self.view(previous)
        context = self.authority.context(identity)
        if not context.available:
            raise ProductError(503, "SERVICE_UNAVAILABLE", context.reason or "当前没有获准建档条件")
        if context.policy_version != previous.policy_version or context_digest(context) != previous.policy_digest:
            raise ProductError(409, "STATE_TRANSITION_INVALID", "协议或校验规则已变化，请重新阅读并准备")
        validate_profile(body, context.rules, self.clock(), allow_uploaded_avatar=True)
        if previous.profile_digest != profile_digest(body) or previous.verification_ref != body.verification_ref:
            raise conflict()
        try:
            evidence = self.authority.verify(
                identity, previous.verification_ref, previous.profile_digest, previous.policy_version
            )
        except ProductError:
            completed = self.preparation(identity.user_id, key)
            if completed is None or completed.child_id is None or completed.completion_hash != request_hash:
                raise
            with connect(self.settings) as connection:
                self.identities.assert_current(connection, session, self.clock(), Role.GUARDIAN)
            return self.children.get(identity.user_id, completed.child_id)
        if evidence.data_origin != previous.data_origin or evidence.data_origin != context.data_origin:
            raise ProductError(403, "GRANT_DENIED", "验证数据类型与当前提交不符")
        child_id = previous.reserved_child_id
        try:
            with connect(self.settings) as connection:
                connection.execute("BEGIN IMMEDIATE")
                now = self.clock()
                self.identities.assert_current(connection, session, now, Role.GUARDIAN)
                row = connection.execute(
                    "SELECT child_id, completion_hash, expires_at FROM onboarding_preparations "
                    "WHERE actor_id = ? AND idempotency_key = ?",
                    (identity.user_id, key),
                ).fetchone()
                if row is None:
                    raise ProductError(404, "RESOURCE_NOT_FOUND", "本次提交准备不再可用")
                if row[0] is not None:
                    if row[1] != request_hash:
                        raise conflict()
                    child_id = str(row[0])
                else:
                    if row[2] <= now.timestamp() or evidence.expires_at <= now:
                        raise ProductError(410, "RESOURCE_EXPIRED", "提交准备或监护核验已过期")
                    if evidence.data_origin == "synthetic":
                        updated = connection.execute(
                            "UPDATE synthetic_child_permissions SET used_child_id = ? "
                            "WHERE verification_ref = ? AND user_id = ? AND profile_digest = ? "
                            "AND used_child_id IS NULL AND expires_at > ?",
                            (
                                child_id,
                                evidence.verification_ref,
                                identity.user_id,
                                previous.profile_digest,
                                now.timestamp(),
                            ),
                        )
                        if updated.rowcount != 1:
                            raise ProductError(
                                409, "STATE_TRANSITION_INVALID", "测试许可已变化或已使用，请核对实际结果"
                            )
                    family = connection.execute(
                        "SELECT family_id FROM product_families WHERE primary_guardian_id = ?", (identity.user_id,)
                    ).fetchone()
                    family_id = str(family[0]) if family else str(uuid4())
                    if family is None:
                        connection.execute(
                            "INSERT INTO product_families VALUES (?, ?, ?, ?)",
                            (family_id, identity.user_id, context.rules.timezone, now.timestamp()),
                        )
                    connection.execute(
                        "INSERT INTO product_children VALUES (?, ?, ?, ?, ?, ?, ?, 'active', 1, ?, ?, ?, ?)",
                        (
                            child_id,
                            family_id,
                            body.nickname,
                            body.birth_date.isoformat() if body.birth_date else None,
                            body.age_years,
                            body.gender.value,
                            body.avatar_asset_id,
                            now.timestamp(),
                            now.timestamp(),
                            identity.user_id,
                            evidence.data_origin,
                        ),
                    )
                    connection.execute(
                        "INSERT INTO guardian_children "
                        "(relationship_id, guardian_id, child_id, role, status, verification_ref, verified_at, "
                        "revision, created_at, updated_at, created_by) "
                        "VALUES (?, ?, ?, 'primary', 'verified', ?, ?, 1, ?, ?, ?)",
                        (
                            str(uuid4()),
                            identity.user_id,
                            child_id,
                            evidence.verification_ref,
                            evidence.verified_at.timestamp(),
                            now.timestamp(),
                            now.timestamp(),
                            identity.user_id,
                        ),
                    )
                    purposes: tuple[ConsentPurpose, ...] = (
                        ("service", "model_improvement") if previous.model_improvement else ("service",)
                    )
                    for purpose in purposes:
                        consent_id = previous.consent_id if purpose == "service" else str(uuid4())
                        connection.execute(
                            "INSERT INTO product_consents VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, 1, ?, ?, ?, ?)",
                            (
                                consent_id,
                                child_id,
                                identity.user_id,
                                purpose,
                                previous.policy_version,
                                evidence.evidence_ref,
                                now.timestamp(),
                                now.timestamp(),
                                now.timestamp(),
                                identity.user_id,
                                evidence.data_origin,
                            ),
                        )
                        connection.execute(
                            "INSERT INTO product_consent_current "
                            "(guardian_id, child_id, purpose, consent_id, revision, created_at, updated_at) "
                            "VALUES (?, ?, ?, ?, 1, ?, ?)",
                            (identity.user_id, child_id, purpose, consent_id, now.timestamp(), now.timestamp()),
                        )
                        store_policy_snapshot(
                            connection,
                            consent_id,
                            ConsentPolicy(
                                available=True,
                                purpose=purpose,
                                data_origin=context.data_origin,
                                policy_version=context.policy_version,
                                documents=context.documents,
                                provisional=context.rules.provisional,
                                approval_ref=context.approval_ref,
                                approved_at=context.approved_at,
                            ),
                        )
                    self.avatars.bind(
                        connection,
                        identity.user_id,
                        child_id,
                        body.avatar_asset_id,
                        previous.consent_id,
                        evidence.data_origin,
                        now,
                    )
                    connection.execute(
                        "INSERT INTO used_child_verifications VALUES (?, ?, ?)",
                        (identity.identity_provider, evidence.verification_ref, child_id),
                    )
                    change = AuditDiff(fields=("child", "guardianRelationship", *purposes), revision=1)
                    connection.execute(
                        "INSERT INTO product_audit_events VALUES "
                        "(?, ?, NULL, ?, 'child', ?, 'child.created', ?, 'service', ?, ?, 'success')",
                        (
                            str(uuid4()),
                            identity.user_id,
                            child_id,
                            child_id,
                            change.model_dump_json(by_alias=True),
                            request_id,
                            now.timestamp(),
                        ),
                    )
                    connection.execute(
                        "UPDATE onboarding_preparations SET child_id = ?, completion_hash = ? "
                        "WHERE actor_id = ? AND idempotency_key = ?",
                        (child_id, request_hash, identity.user_id, key),
                    )
        except sqlite3.IntegrityError:
            raise ProductError(409, "STATE_TRANSITION_INVALID", "提交关联已变化，请先核对实际建档结果") from None
        return self.children.get(identity.user_id, child_id)
