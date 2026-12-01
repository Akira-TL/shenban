import hashlib
import hmac
import sqlite3
from uuid import UUID

from shenban.product.access import ProductAccess
from shenban.product.children.onboarding.service import require_key
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.families.relationships.models import FamilyRelationshipOperation, RevokeFamilyRelationship
from shenban.product.families.relationships.schema import SCHEMA
from shenban.product.families.relationships.store import audit_event, member, operation_from_row
from shenban.product.grants.ownership import require_owner
from shenban.product.identity.models import ActiveSession


class FamilyRelationships:
    def __init__(self, access: ProductAccess) -> None:
        self.settings, self.clock, self.identities = access.settings, access.clock, access.identities
        with connect(self.settings) as connection:
            connection.executescript(SCHEMA)

    def revoke(
        self,
        session: ActiveSession,
        child_id: str,
        relationship_id: str,
        body: RevokeFamilyRelationship,
        key: str | None,
        request_id: str,
    ) -> FamilyRelationshipOperation:
        try:
            operation_id = str(UUID(require_key(key)))
        except ValueError:
            raise ProductError(422, "VALIDATION_FAILED", "请提供本次关系撤销的稳定UUID提交标识") from None
        key_digest = hashlib.sha256(operation_id.encode()).hexdigest()
        digest = hashlib.sha256(
            (child_id + "/" + relationship_id + "/" + body.model_dump_json(by_alias=True)).encode()
        ).hexdigest()
        try:
            with connect(self.settings) as connection:
                connection.row_factory = sqlite3.Row
                connection.execute("BEGIN IMMEDIATE")
                now = self.clock()
                owner = require_owner(connection, self.settings, self.identities, session, child_id, now)
                cached = connection.execute(
                    "SELECT * FROM product_family_relationship_operations WHERE actor_id = ? AND key_digest = ?",
                    (owner.identity.user_id, key_digest),
                ).fetchone()
                if cached is not None:
                    if (
                        cached["child_id"] != child_id
                        or cached["relationship_id"] != relationship_id
                        or not hmac.compare_digest(cached["request_digest"], digest)
                    ):
                        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "原提交标识已用于其他孩子、关系或撤销内容")
                    return operation_from_row(cached, owner.data_origin)
                before = member(connection, child_id, relationship_id, owner.data_origin)
                if before.role != "co_guardian":
                    raise ProductError(409, "STATE_TRANSITION_INVALID", "此入口不能撤销主监护关系或转让主监护资格")
                if before.revision != body.expected_revision:
                    raise ProductError(
                        409, "REVISION_CONFLICT", "监护关系已有变化，请重新读取", current_revision=before.revision
                    )
                if before.relationship_status != "verified" or before.verified_at is None or before.verified_at > now:
                    raise ProductError(409, "STATE_TRANSITION_INVALID", "这项共同监护关系当前不可撤销，请重新读取")
                changed = connection.execute(
                    "UPDATE guardian_children SET status = 'revoked', revision = revision + 1, updated_at = ? "
                    "WHERE relationship_id = ? AND child_id = ? AND role = 'co_guardian' "
                    "AND status = 'verified' AND revision = ?",
                    (now.timestamp(), relationship_id, child_id, body.expected_revision),
                )
                if changed.rowcount != 1:
                    raise ProductError(409, "REVISION_CONFLICT", "监护关系已变化，请重新读取")
                after = member(connection, child_id, relationship_id, owner.data_origin)
                result = FamilyRelationshipOperation(operation_id=operation_id, child_id=child_id, result=after)
                connection.execute(
                    "INSERT INTO product_family_relationship_operations "
                    "(actor_id, child_id, relationship_id, owner_relationship_id, owner_relationship_revision, "
                    "operation_id, key_digest, request_digest, result_json, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        owner.identity.user_id,
                        child_id,
                        relationship_id,
                        owner.relationship_id,
                        owner.relationship_revision,
                        operation_id,
                        key_digest,
                        digest,
                        result.model_dump_json(by_alias=True),
                        now.timestamp(),
                    ),
                )
                connection.execute(
                    "INSERT INTO product_family_relationship_revocations "
                    "(relationship_id, child_id, actor_id, operation_id, request_id, reason, before_json, after_json, "
                    "occurred_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        relationship_id,
                        child_id,
                        owner.identity.user_id,
                        operation_id,
                        request_id,
                        body.reason,
                        before.model_dump_json(by_alias=True),
                        after.model_dump_json(by_alias=True),
                        now.timestamp(),
                    ),
                )
                audit_event(connection, owner.identity.user_id, after, request_id, now)
                return result
        except sqlite3.Error:
            raise ProductError(
                503, "SERVICE_UNAVAILABLE", "关系撤销事务尚未完成，请保留原提交标识重新核对", retryable=True
            ) from None

    def operation(self, session: ActiveSession, child_id: str, operation_id: str) -> FamilyRelationshipOperation:
        try:
            with connect(self.settings) as connection:
                connection.row_factory = sqlite3.Row
                connection.execute("BEGIN")
                owner = require_owner(connection, self.settings, self.identities, session, child_id, self.clock())
                row = connection.execute(
                    "SELECT * FROM product_family_relationship_operations "
                    "WHERE actor_id = ? AND child_id = ? AND operation_id = ?",
                    (owner.identity.user_id, child_id, operation_id),
                ).fetchone()
                if row is None:
                    raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前主监护本人可读取的关系原操作")
                return operation_from_row(row, owner.data_origin)
        except sqlite3.Error:
            raise ProductError(
                503, "SERVICE_UNAVAILABLE", "关系原操作当前不可读取，请稍后重试", retryable=True
            ) from None
