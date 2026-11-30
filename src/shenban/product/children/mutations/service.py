import hashlib
import sqlite3
from uuid import UUID, uuid4

from shenban.product.avatars.store import AvatarStore
from shenban.product.children.models import ChildProfile, ChildView
from shenban.product.children.mutations.models import Action, ArchiveChild, ChildOperation, ProfilePatch
from shenban.product.children.onboarding.policy import OnboardingAuthority
from shenban.product.children.onboarding.service import AuditDiff, require_key
from shenban.product.children.onboarding.validation import validate_profile
from shenban.product.children.store import ChildStore
from shenban.product.database import Clock, ProductSettings, connect, utc_now
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession, Role
from shenban.product.identity.store import IdentityStore

SCHEMA = """
CREATE TABLE IF NOT EXISTS child_mutations (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    action TEXT NOT NULL CHECK(action IN ('update','archive')),
    key_digest TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    result_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY(actor_id, operation_id),
    UNIQUE(actor_id, action, key_digest)
);
"""


def operation_id(key: str) -> str:
    try:
        return str(UUID(key))
    except ValueError:
        return str(uuid4())


class ChildMutations:
    def __init__(self, settings: ProductSettings, clock: Clock = utc_now) -> None:
        self.settings = settings
        self.clock = clock
        self.children = ChildStore(settings, clock)
        self.identities = IdentityStore(settings)
        self.avatars = AvatarStore(settings, clock)
        self.authority = OnboardingAuthority(settings, clock)
        with connect(settings) as connection:
            connection.executescript(SCHEMA)

    def visible(
        self, connection: sqlite3.Connection, actor_id: str, child_id: str, *, include_archived: bool = False
    ) -> ChildView:
        cursor = connection.cursor()
        cursor.row_factory = sqlite3.Row
        row = cursor.execute(
            "SELECT c.* FROM product_children c JOIN guardian_children g ON g.child_id = c.child_id "
            "WHERE g.guardian_id = ? AND g.child_id = ? AND g.status = 'verified' AND c.status = 'active' "
            "AND (? OR g.archived_at IS NULL) "
            "AND g.verified_at IS NOT NULL AND g.verified_at <= ? AND (? OR c.data_origin = 'real')",
            (actor_id, child_id, include_archived, self.clock().timestamp(), self.settings.allow_synthetic_data),
        ).fetchone()
        if row is None:
            raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可访问的儿童档案")
        return ChildView.model_validate(dict(row))

    def service_allowed(self, connection: sqlite3.Connection, actor_id: str, child: ChildView) -> None:
        now = self.clock().timestamp()
        row = connection.execute(
            "SELECT 1 FROM product_consents WHERE child_id = ? AND guardian_id = ? AND purpose = 'service' "
            "AND data_origin = ? AND revoked_at IS NULL AND granted_at <= ? "
            "AND (expires_at IS NULL OR expires_at > ?)",
            (child.child_id, actor_id, child.data_origin, now, now),
        ).fetchone()
        if row is None:
            raise ProductError(403, "GRANT_DENIED", "当前必要服务用途未生效，不能修改档案")

    def replay(
        self, connection: sqlite3.Connection, actor_id: str, key_digest: str, request_digest: str, action: Action
    ) -> ChildOperation | None:
        row = connection.execute(
            "SELECT operation_id, child_id, request_digest, result_json FROM child_mutations "
            "WHERE actor_id = ? AND action = ? AND key_digest = ?",
            (actor_id, action, key_digest),
        ).fetchone()
        if row is None:
            return None
        if row[2] != request_digest:
            raise ProductError(409, "IDEMPOTENCY_MISMATCH", "提交标识已用于不同内容，请核对原提交")
        return ChildOperation(
            operation_id=row[0], child_id=row[1], action=action, result=ChildView.model_validate_json(row[3])
        )

    def receipt(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        key: str,
        digest: str,
        action: Action,
        result: ChildView,
        request_id: str,
        relationship_revision: int | None = None,
    ) -> ChildOperation:
        identifier = operation_id(key)
        now = self.clock().timestamp()
        actor_id = session.identity.user_id
        connection.execute(
            "INSERT INTO child_mutations VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                actor_id,
                identifier,
                result.child_id,
                action,
                hashlib.sha256(key.encode()).hexdigest(),
                digest,
                result.model_dump_json(by_alias=True),
                now,
            ),
        )
        change = AuditDiff(
            fields=("profile",) if action == "update" else ("guardianRelationship.archived",),
            revision=relationship_revision if relationship_revision is not None else result.revision,
        )
        connection.execute(
            "INSERT INTO product_audit_events VALUES (?, ?, NULL, ?, 'child', ?, ?, ?, 'service', ?, ?, 'success')",
            (
                str(uuid4()),
                actor_id,
                result.child_id,
                result.child_id,
                f"child.{action}",
                change.model_dump_json(by_alias=True),
                request_id,
                now,
            ),
        )
        return ChildOperation(operation_id=identifier, child_id=result.child_id, action=action, result=result)

    def update(
        self, session: ActiveSession, child_id: str, body: ProfilePatch, key: str | None, request_id: str
    ) -> ChildOperation:
        key = require_key(key)
        digest = hashlib.sha256(
            (child_id + "/" + body.model_dump_json(exclude_unset=True, by_alias=True)).encode()
        ).hexdigest()
        key_digest = hashlib.sha256(key.encode()).hexdigest()
        context = self.authority.context(session.identity)
        if not context.available:
            raise ProductError(503, "SERVICE_UNAVAILABLE", context.reason or "当前档案规则不可用")
        try:
            with connect(self.settings) as connection:
                connection.execute("BEGIN IMMEDIATE")
                now = self.clock()
                actor_id = session.identity.user_id
                self.identities.assert_current(connection, session, now, Role.GUARDIAN)
                previous = self.children.project(actor_id, (self.visible(connection, actor_id, child_id),))[0]
                if previous.data_origin != context.data_origin:
                    raise ProductError(403, "GRANT_DENIED", "档案来源与当前身份适用规则不符")
                self.service_allowed(connection, actor_id, previous)
                cached = self.replay(connection, actor_id, key_digest, digest, "update")
                if cached is not None:
                    return cached
                if previous.revision != body.expected_revision:
                    raise ProductError(
                        409,
                        "REVISION_CONFLICT",
                        "档案已有更新，当前草稿已保留，请核对最新资料",
                        current_revision=previous.revision,
                    )
                fields = body.model_fields_set
                birth = body.birth_date if "birth_date" in fields else previous.birth_date
                age = body.age_years if "age_years" in fields else previous.age_years
                if "birth_date" in fields and body.birth_date is not None and "age_years" not in fields:
                    age = None
                profile = ChildProfile(
                    nickname=body.nickname if body.nickname is not None else previous.nickname,
                    birth_date=birth,
                    age_years=age,
                    gender=body.gender if body.gender is not None else previous.gender,
                    avatar_asset_id=body.avatar_asset_id if "avatar_asset_id" in fields else previous.avatar_asset_id,
                )
                validate_profile(profile, context.rules, now, allow_uploaded_avatar=True)
                connection.execute(
                    "UPDATE product_children SET nickname = ?, birth_date = ?, age_years = ?, gender = ?, "
                    "avatar_asset_id = ?, revision = revision + 1, updated_at = ? WHERE child_id = ? AND revision = ?",
                    (
                        profile.nickname,
                        profile.birth_date.isoformat() if profile.birth_date else None,
                        profile.age_years,
                        profile.gender.value,
                        profile.avatar_asset_id,
                        now.timestamp(),
                        child_id,
                        body.expected_revision,
                    ),
                )
                if "avatar_asset_id" in fields:
                    self.avatars.bind(
                        connection, actor_id, child_id, profile.avatar_asset_id, None, previous.data_origin, now
                    )
                result = self.visible(connection, actor_id, child_id)
                result = self.children.project(actor_id, (result,))[0]
                return self.receipt(connection, session, key, digest, "update", result, request_id)
        except sqlite3.IntegrityError:
            raise ProductError(409, "IDEMPOTENCY_MISMATCH", "操作标识已被使用，请核对原提交") from None

    def operation(self, session: ActiveSession, identifier: str) -> ChildOperation:
        with connect(self.settings) as connection:
            self.identities.assert_current(connection, session, self.clock(), Role.GUARDIAN)
            row = connection.execute(
                "SELECT child_id, action, result_json FROM child_mutations WHERE actor_id = ? AND operation_id = ?",
                (session.identity.user_id, identifier),
            ).fetchone()
            if row is None:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可访问的档案提交")
            self.visible(connection, session.identity.user_id, row[0], include_archived=row[1] == "archive")
            return ChildOperation(
                operation_id=identifier, child_id=row[0], action=row[1], result=ChildView.model_validate_json(row[2])
            )

    def archive(
        self, session: ActiveSession, child_id: str, body: ArchiveChild, key: str | None, request_id: str
    ) -> ChildOperation:
        key = require_key(key)
        digest = hashlib.sha256((child_id + "/" + body.model_dump_json(by_alias=True)).encode()).hexdigest()
        key_digest = hashlib.sha256(key.encode()).hexdigest()
        context = self.authority.context(session.identity)
        if not context.available:
            raise ProductError(503, "SERVICE_UNAVAILABLE", context.reason or "当前归档规则不可用")
        try:
            with connect(self.settings) as connection:
                connection.execute("BEGIN IMMEDIATE")
                now = self.clock()
                actor_id = session.identity.user_id
                self.identities.assert_current(connection, session, now, Role.GUARDIAN)
                previous = self.children.project(
                    actor_id, (self.visible(connection, actor_id, child_id, include_archived=True),)
                )[0]
                cached = self.replay(connection, actor_id, key_digest, digest, "archive")
                if cached is not None:
                    return cached
                if previous.data_origin != context.data_origin:
                    raise ProductError(403, "GRANT_DENIED", "当前规则不适用于这份档案")
                relation = connection.execute(
                    "SELECT relationship_id, revision, archived_at FROM guardian_children "
                    "WHERE guardian_id = ? AND child_id = ?",
                    (actor_id, child_id),
                ).fetchone()
                if relation is None or relation[2] is not None:
                    raise ProductError(404, "RESOURCE_NOT_FOUND", "当前没有此儿童的活动关联")
                if previous.revision != body.expected_revision:
                    raise ProductError(
                        409, "REVISION_CONFLICT", "档案已有更新，请核对后再归档", current_revision=previous.revision
                    )
                count = connection.execute(
                    "SELECT count(*) FROM guardian_children g JOIN product_children c ON c.child_id = g.child_id "
                    "WHERE g.guardian_id = ? AND g.status = 'verified' AND g.archived_at IS NULL "
                    "AND g.verified_at IS NOT NULL AND g.verified_at <= ? AND c.status = 'active' "
                    "AND (? OR c.data_origin = 'real')",
                    (actor_id, now.timestamp(), self.settings.allow_synthetic_data),
                ).fetchone()[0]
                if count <= 1 and not context.rules.allow_last_archive:
                    raise ProductError(409, "POLICY_REVIEW_REQUIRED", "当前规则尚未允许归档最后一位儿童")
                connection.execute(
                    "UPDATE guardian_children SET archived_at = ?, archive_reason = ?, revision = revision + 1, "
                    "updated_at = ? WHERE relationship_id = ? AND revision = ? AND archived_at IS NULL",
                    (now.timestamp(), body.reason, now.timestamp(), relation[0], relation[1]),
                )
                result = previous.model_copy(update={"status": "archived", "capabilities": ()})
                return self.receipt(
                    connection,
                    session,
                    key,
                    digest,
                    "archive",
                    result,
                    request_id,
                    relationship_revision=int(relation[1]) + 1,
                )
        except sqlite3.IntegrityError:
            raise ProductError(409, "IDEMPOTENCY_MISMATCH", "操作标识已被使用，请核对原提交") from None
