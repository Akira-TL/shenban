import hashlib
import sqlite3
from datetime import datetime
from uuid import UUID, uuid4

from shenban.product.children.models import ConsentPurpose, ConsentView
from shenban.product.children.onboarding.service import AuditDiff, RegistrationService, require_key
from shenban.product.consents.current import store_policy_snapshot
from shenban.product.consents.issuance.models import (
    ConsentContext,
    ConsentCreatedEvent,
    ConsentOperation,
    ConsentPolicy,
    ConsentSubject,
    ConsentVerificationQuery,
    CreateConsent,
    VerifiedConsentEvidence,
    policy_digest,
)
from shenban.product.consents.issuance.policy import ConsentAuthority
from shenban.product.consents.issuance.schema import SCHEMA
from shenban.product.consents.schema import SCHEMA as CONSENT_SCHEMA
from shenban.product.database import Clock, ProductSettings, connect, utc_now
from shenban.product.errors import FieldError, ProductError
from shenban.product.identity.models import ActiveSession, IdentityView, Role
from shenban.product.identity.store import IdentityStore


class ConsentIssuanceService:
    def __init__(self, settings: ProductSettings, clock: Clock = utc_now) -> None:
        self.settings, self.clock = settings, clock
        RegistrationService(settings, clock)
        self.identities = IdentityStore(settings)
        self.authority = ConsentAuthority(settings, clock)
        with connect(settings) as connection:
            connection.executescript(CONSENT_SCHEMA)
            connection.executescript(SCHEMA)

    def identity(self, connection: sqlite3.Connection, session: ActiveSession, now: datetime) -> IdentityView:
        self.identities.assert_current(connection, session, now, Role.GUARDIAN)
        identity = self.identities.identity(connection, session.identity.user_id, now=now)
        if (identity.identity_provider, identity.identity_subject) != (
            session.identity.identity_provider,
            session.identity.identity_subject,
        ):
            raise ProductError(401, "SESSION_EXPIRED", "账号身份已有变化，请重新登录")
        if identity.verified_at != session.identity.verified_at or (
            identity.verified_at is not None and identity.verified_at > now
        ):
            raise ProductError(403, "GRANT_DENIED", "账号核验状态已有变化，请重新核验后继续")
        return identity

    def subject(
        self,
        connection: sqlite3.Connection,
        actor_id: str,
        child_id: str,
        purpose: ConsentPurpose,
        now: datetime,
        *,
        include_archived: bool = False,
    ) -> ConsentSubject:
        cursor = connection.cursor()
        cursor.row_factory = sqlite3.Row
        row = cursor.execute(
            "SELECT c.child_id, c.data_origin, g.relationship_id, g.revision AS relationship_revision, "
            "selected.consent_id AS current_consent_id, "
            "coalesce(selected.revision, floor.revision, 0) AS current_revision "
            "FROM product_children c JOIN guardian_children g ON g.child_id = c.child_id "
            "LEFT JOIN product_consent_current selected ON selected.child_id = c.child_id "
            "AND selected.guardian_id = g.guardian_id AND selected.purpose = ? "
            "LEFT JOIN product_consent_recovery_floors floor ON floor.child_id = c.child_id "
            "AND floor.guardian_id = g.guardian_id AND floor.purpose = ? "
            "WHERE c.child_id = ? AND g.guardian_id = ? AND g.status = 'verified' "
            "AND g.verified_at IS NOT NULL AND g.verified_at <= ? AND c.status = 'active' "
            "AND (? OR g.archived_at IS NULL) AND (? OR c.data_origin = 'real')",
            (
                purpose,
                purpose,
                child_id,
                actor_id,
                now.timestamp(),
                include_archived,
                self.settings.allow_synthetic_data,
            ),
        ).fetchone()
        if row is None:
            raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可管理这项用途的儿童档案")
        return ConsentSubject.model_validate(dict(row))

    @staticmethod
    def current_record(
        connection: sqlite3.Connection, actor_id: str, subject: ConsentSubject, purpose: ConsentPurpose
    ) -> ConsentView | None:
        if subject.current_consent_id is None:
            return None
        cursor = connection.cursor()
        cursor.row_factory = sqlite3.Row
        row = cursor.execute(
            "SELECT * FROM product_consents WHERE consent_id = ? AND guardian_id = ? AND child_id = ? "
            "AND purpose = ? AND data_origin = ?",
            (subject.current_consent_id, actor_id, subject.child_id, purpose, subject.data_origin),
        ).fetchone()
        if row is None:
            raise ProductError(409, "STATE_TRANSITION_INVALID", "当前用途记录需要重新核对")
        return ConsentView.model_validate(dict(row))

    def context(self, session: ActiveSession, child_id: str, purpose: ConsentPurpose) -> ConsentContext:
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            identity = self.identity(connection, session, self.clock())
            subject = self.subject(connection, identity.user_id, child_id, purpose, self.clock())
        policy = self.authority.context(identity, subject, purpose)
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            self.identity(connection, session, self.clock())
            latest = self.subject(connection, identity.user_id, child_id, purpose, self.clock())
            if latest != subject:
                raise self.changed(latest)
            record = self.current_record(connection, identity.user_id, subject, purpose)
        return ConsentContext(
            **policy.model_dump(), child_id=child_id, current_consent=record, current_revision=subject.current_revision
        )

    @staticmethod
    def expiry(expires_at: datetime | None, now: datetime) -> None:
        if expires_at is not None and expires_at <= now:
            raise ProductError(
                422,
                "VALIDATION_FAILED",
                "用途到期时刻必须晚于当前时间",
                (FieldError(field="expiresAt", code="INVALID_EXPIRY", message="请选择未来的到期时刻"),),
            )

    @staticmethod
    def ready(policy: ConsentPolicy, body: CreateConsent) -> None:
        if not policy.available or not policy.policy_version:
            raise ProductError(503, "SERVICE_UNAVAILABLE", policy.reason or "这项用途的完整文档尚不可用")
        if body.policy_version != policy.policy_version:
            raise ProductError(409, "STATE_TRANSITION_INVALID", "用途文档版本已有变化，请重新阅读并确认")

    @staticmethod
    def query(
        identity: IdentityView, subject: ConsentSubject, policy: ConsentPolicy, body: CreateConsent
    ) -> ConsentVerificationQuery:
        return ConsentVerificationQuery(
            identity_provider=identity.identity_provider,
            identity_subject=identity.identity_subject,
            child_id=subject.child_id,
            purpose=body.purpose,
            relationship_id=subject.relationship_id,
            relationship_revision=subject.relationship_revision,
            policy_version=body.policy_version,
            policy_digest=policy_digest(policy),
            current_consent_id=subject.current_consent_id,
            current_revision=subject.current_revision,
            consent_expires_at=body.expires_at,
            evidence_ref=body.evidence_ref,
        )

    def cached(
        self, connection: sqlite3.Connection, actor_id: str, child_id: str, key_digest: str, request_digest: str
    ) -> ConsentOperation | None:
        row = connection.execute(
            "SELECT request_digest, result_json FROM product_consent_creations "
            "WHERE actor_id = ? AND child_id = ? AND key_digest = ?",
            (actor_id, child_id, key_digest),
        ).fetchone()
        if row is None:
            return None
        if row[0] != request_digest:
            raise ProductError(409, "IDEMPOTENCY_MISMATCH", "原提交标识已用于不同的用途确认内容")
        return ConsentOperation.model_validate_json(row[1])

    def lookup(
        self, session: ActiveSession, child_id: str, body: CreateConsent, key_digest: str, request_digest: str
    ) -> ConsentOperation | None:
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            identity = self.identity(connection, session, self.clock())
            self.subject(connection, identity.user_id, child_id, body.purpose, self.clock(), include_archived=True)
            return self.cached(connection, identity.user_id, child_id, key_digest, request_digest)

    def create(
        self, session: ActiveSession, child_id: str, body: CreateConsent, key: str | None, request_id: str
    ) -> ConsentOperation:
        key = require_key(key)
        key_digest = hashlib.sha256(key.encode()).hexdigest()
        request_digest = hashlib.sha256((child_id + "/" + body.model_dump_json(by_alias=True)).encode()).hexdigest()
        cached = self.lookup(session, child_id, body, key_digest, request_digest)
        if cached is not None:
            return cached
        self.expiry(body.expires_at, self.clock())
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            identity = self.identity(connection, session, self.clock())
            subject = self.subject(connection, identity.user_id, child_id, body.purpose, self.clock())
        policy = self.authority.context(identity, subject, body.purpose)
        self.ready(policy, body)
        query = self.query(identity, subject, policy, body)
        try:
            evidence = self.authority.verify(identity, query, subject.data_origin)
        except ProductError:
            completed = self.lookup(session, child_id, body, key_digest, request_digest)
            if completed is not None:
                return completed
            raise
        return self.commit(session, subject, policy, body, evidence, key, key_digest, request_digest, request_id)

    def commit(
        self,
        session: ActiveSession,
        subject: ConsentSubject,
        policy: ConsentPolicy,
        body: CreateConsent,
        evidence: VerifiedConsentEvidence,
        key: str,
        key_digest: str,
        request_digest: str,
        request_id: str,
    ) -> ConsentOperation:
        try:
            with connect(self.settings) as connection:
                connection.execute("BEGIN IMMEDIATE")
                now = self.clock()
                identity = self.identity(connection, session, now)
                latest = self.subject(
                    connection, identity.user_id, subject.child_id, body.purpose, now, include_archived=True
                )
                cached = self.cached(connection, identity.user_id, subject.child_id, key_digest, request_digest)
                if cached is not None:
                    return cached
                active = self.subject(connection, identity.user_id, subject.child_id, body.purpose, now)
                if latest != subject or active != subject:
                    raise self.changed(latest)
                self.expiry(body.expires_at, now)
                if not evidence.verified_at <= now < evidence.valid_until:
                    raise ProductError(403, "GRANT_DENIED", "本次用途确认凭据已过期")
                value = ConsentView(
                    consent_id=str(uuid4()),
                    child_id=subject.child_id,
                    guardian_id=identity.user_id,
                    purpose=body.purpose,
                    policy_version=body.policy_version,
                    evidence_ref=evidence.evidence_ref,
                    granted_at=now,
                    expires_at=body.expires_at,
                    revision=1,
                    created_at=now,
                    updated_at=now,
                    created_by=identity.user_id,
                    data_origin=subject.data_origin,
                )
                connection.execute(
                    "INSERT INTO product_consents "
                    "(consent_id, child_id, guardian_id, purpose, policy_version, evidence_ref, granted_at, "
                    "expires_at, "
                    "revoked_at, revision, created_at, updated_at, created_by, data_origin) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, 1, ?, ?, ?, ?)",
                    (
                        value.consent_id,
                        value.child_id,
                        value.guardian_id,
                        value.purpose,
                        value.policy_version,
                        value.evidence_ref,
                        now.timestamp(),
                        value.expires_at.timestamp() if value.expires_at else None,
                        now.timestamp(),
                        now.timestamp(),
                        identity.user_id,
                        value.data_origin,
                    ),
                )
                self.select_current(connection, identity.user_id, subject, value, now)
                store_policy_snapshot(connection, value.consent_id, policy)
                if evidence.data_origin == "synthetic":
                    self.authority.synthetic.consume(connection, identity.user_id, evidence, value.consent_id, now)
                connection.execute(
                    "INSERT INTO product_consent_evidence "
                    "(consent_id, identity_provider, evidence_ref, evidence_json, created_at) VALUES (?, ?, ?, ?, ?)",
                    (
                        value.consent_id,
                        identity.identity_provider,
                        evidence.evidence_ref,
                        evidence.model_dump_json(by_alias=True),
                        now.timestamp(),
                    ),
                )
                try:
                    operation_id = str(UUID(key))
                except ValueError:
                    operation_id = str(uuid4())
                operation = ConsentOperation(operation_id=operation_id, child_id=subject.child_id, result=value)
                connection.execute(
                    "INSERT INTO product_consent_creations "
                    "(actor_id, child_id, operation_id, key_digest, request_digest, result_json, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        identity.user_id,
                        subject.child_id,
                        operation_id,
                        key_digest,
                        request_digest,
                        operation.model_dump_json(by_alias=True),
                        now.timestamp(),
                    ),
                )
                change = AuditDiff(fields=("consent", "currentConsent"), revision=1)
                connection.execute(
                    "INSERT INTO product_audit_events "
                    "(audit_id, actor_id, org_id, child_id, resource_type, resource_id, action, diff, purpose, "
                    "request_id, server_time, result) "
                    "VALUES (?, ?, NULL, ?, 'consent', ?, 'consent.created', ?, ?, ?, ?, 'success')",
                    (
                        str(uuid4()),
                        identity.user_id,
                        subject.child_id,
                        value.consent_id,
                        change.model_dump_json(by_alias=True),
                        body.purpose,
                        request_id,
                        now.timestamp(),
                    ),
                )
                event = ConsentCreatedEvent(
                    consent_id=value.consent_id,
                    purpose=body.purpose,
                    previous_consent_id=subject.current_consent_id,
                    current_revision=subject.current_revision + 1,
                )
                connection.execute(
                    "INSERT INTO product_outbox "
                    "(event_id, event_type, resource_id, child_id, resource_version, occurred_at, payload_json) "
                    "VALUES (?, 'consent.created', ?, ?, 1, ?, ?)",
                    (
                        str(uuid4()),
                        value.consent_id,
                        subject.child_id,
                        now.timestamp(),
                        event.model_dump_json(by_alias=True),
                    ),
                )
                return operation
        except sqlite3.IntegrityError:
            raise ProductError(409, "STATE_TRANSITION_INVALID", "确认凭据或用途版本已被使用，请查询原操作") from None

    @staticmethod
    def select_current(
        connection: sqlite3.Connection, actor_id: str, subject: ConsentSubject, value: ConsentView, now: datetime
    ) -> None:
        if subject.current_consent_id is None:
            connection.execute(
                "INSERT INTO product_consent_current "
                "(guardian_id, child_id, purpose, consent_id, revision, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    actor_id,
                    subject.child_id,
                    value.purpose,
                    value.consent_id,
                    subject.current_revision + 1,
                    now.timestamp(),
                    now.timestamp(),
                ),
            )
        else:
            result = connection.execute(
                "UPDATE product_consent_current SET consent_id = ?, revision = revision + 1, updated_at = ? "
                "WHERE guardian_id = ? AND child_id = ? AND purpose = ? AND consent_id = ? AND revision = ?",
                (
                    value.consent_id,
                    now.timestamp(),
                    actor_id,
                    subject.child_id,
                    value.purpose,
                    subject.current_consent_id,
                    subject.current_revision,
                ),
            )
            if result.rowcount != 1:
                raise ConsentIssuanceService.changed(subject)

    def operation(self, session: ActiveSession, child_id: str, operation_id: str) -> ConsentOperation:
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            identity = self.identity(connection, session, self.clock())
            row = connection.execute(
                "SELECT result_json FROM product_consent_creations "
                "WHERE actor_id = ? AND child_id = ? AND operation_id = ?",
                (identity.user_id, child_id, operation_id),
            ).fetchone()
            if row is None:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可读取的用途确认操作")
            operation = ConsentOperation.model_validate_json(row[0])
            self.subject(
                connection, identity.user_id, child_id, operation.result.purpose, self.clock(), include_archived=True
            )
            return operation

    @staticmethod
    def changed(subject: ConsentSubject) -> ProductError:
        return ProductError(
            409, "REVISION_CONFLICT", "儿童关系或当前同意已变化，请重新核验", current_revision=subject.current_revision
        )


def issue_synthetic_consent_permission(
    settings: ProductSettings,
    user_id: str,
    child_id: str,
    purpose: ConsentPurpose,
    *,
    expires_at: datetime | None = None,
    include_speaker_consent: bool = False,
    clock: Clock = utc_now,
) -> VerifiedConsentEvidence:
    if not settings.allow_synthetic_data:
        raise ValueError("未明确启用虚构资料测试模式")
    service = ConsentIssuanceService(settings, clock)
    with connect(settings) as connection:
        connection.execute("BEGIN")
        identity = service.identities.identity(connection, user_id, now=clock())
        if (
            identity.identity_provider != "local_research"
            or identity.status != "active"
            or Role.GUARDIAN not in identity.roles
        ):
            raise ValueError("用途测试许可只供有效的本机监护测试账号")
        subject = service.subject(connection, user_id, child_id, purpose, clock())
    if subject.data_origin != "synthetic":
        raise ValueError("用途测试许可不能用于真实儿童资料")
    policy = service.authority.context(identity, subject, purpose)
    body = CreateConsent(
        purpose=purpose, policy_version=policy.policy_version or "", evidence_ref=str(uuid4()), expires_at=expires_at
    )
    service.ready(policy, body)
    service.expiry(body.expires_at, clock())
    query = service.query(identity, subject, policy, body)
    return service.authority.synthetic.issue(user_id, query, clock(), include_speaker_consent=include_speaker_consent)
