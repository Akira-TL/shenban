import sqlite3

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.families.invitation_revocations.models import (
    FamilyInvitationRevocationOperation,
    RevokeFamilyInvitation,
)
from shenban.product.families.invitation_revocations.schema import SCHEMA
from shenban.product.families.invitation_revocations.store import (
    append_event,
    load_operation,
    request_digest,
    unavailable,
)
from shenban.product.families.invitations.ownership import require_family_owner, require_record_owner
from shenban.product.families.invitations.resources import current_view
from shenban.product.families.invitations.schema import read_record
from shenban.product.identity.models import ActiveSession


class FamilyInvitationRevocations:
    def __init__(self, access: ProductAccess) -> None:
        self.settings, self.clock, self.identities = access.settings, access.clock, access.identities
        with connect(self.settings) as connection:
            connection.executescript(SCHEMA)

    def revoke(
        self,
        session: ActiveSession,
        child_id: str,
        invitation_id: str,
        body: RevokeFamilyInvitation,
        operation_id: str,
        request_id: str,
    ) -> FamilyInvitationRevocationOperation:
        digest = request_digest(child_id, invitation_id, body)
        try:
            with connect(self.settings) as connection:
                connection.execute("BEGIN IMMEDIATE")
                now = self.clock()
                owner = require_family_owner(connection, self.settings, self.identities, session, child_id, now)
                cached_key = connection.execute(
                    "SELECT child_id, invitation_id, request_digest FROM product_family_invitation_revocations "
                    "WHERE actor_id = ? AND operation_id = ?",
                    (owner.identity.user_id, operation_id),
                ).fetchone()
                if cached_key is not None:
                    if (str(cached_key[0]), str(cached_key[1]), str(cached_key[2])) != (
                        child_id,
                        invitation_id,
                        digest,
                    ):
                        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "原撤回操作标识已用于不同的孩子、邀请或内容")
                    cached = load_operation(connection, owner, operation_id)
                    if cached is None:
                        raise unavailable()
                    return cached.operation
                record = read_record(connection, invitation_id, child_id=child_id, actor_id=owner.identity.user_id)
                require_record_owner(owner, record)
                if record.view.status in ("accepted", "revoked"):
                    raise ProductError(409, "STATE_TRANSITION_INVALID", "已接受或已撤回的邀请不能再次撤回")
                if record.view.status == "expired" or record.view.expires_at <= now:
                    raise ProductError(410, "INVITATION_EXPIRED", "这份家庭邀请已经到期")
                if record.view.revision != body.expected_revision:
                    raise ProductError(
                        409,
                        "REVISION_CONFLICT",
                        "家庭邀请版本已有变化，请重新读取",
                        current_revision=record.view.revision,
                    )
                before = current_view(record, now, record.prepared.binding.owner == owner.binding)
                changed = connection.execute(
                    "UPDATE product_family_invitations SET status = 'revoked', revision = revision + 1, updated_at = ? "
                    "WHERE invitation_id = ? AND child_id = ? AND inviter_id = ? AND status = 'invited' "
                    "AND revision = ? AND expires_at > ?",
                    (
                        now.timestamp(),
                        invitation_id,
                        child_id,
                        owner.identity.user_id,
                        body.expected_revision,
                        now.timestamp(),
                    ),
                )
                if changed.rowcount != 1:
                    raise ProductError(409, "STATE_TRANSITION_INVALID", "家庭邀请状态已有变化，请读取当前事实")
                after = read_record(connection, invitation_id, child_id=child_id, actor_id=owner.identity.user_id).view
                result = FamilyInvitationRevocationOperation(operation_id=operation_id, child_id=child_id, result=after)
                connection.execute(
                    "INSERT INTO product_family_invitation_revocations "
                    "(actor_id, operation_id, child_id, family_id, invitation_id, expected_revision, "
                    "request_digest, reason, "
                    "before_json, after_json, result_json, request_id, created_at, data_origin) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        owner.identity.user_id,
                        operation_id,
                        child_id,
                        after.family_id,
                        invitation_id,
                        body.expected_revision,
                        digest,
                        body.reason,
                        before.model_dump_json(by_alias=True),
                        after.model_dump_json(by_alias=True),
                        result.model_dump_json(by_alias=True),
                        request_id,
                        now.timestamp(),
                        after.data_origin,
                    ),
                )
                append_event(connection, after, owner.identity.user_id, request_id, now)
                return result
        except sqlite3.Error:
            raise unavailable() from None

    def operation(
        self, session: ActiveSession, child_id: str, operation_id: str
    ) -> FamilyInvitationRevocationOperation:
        try:
            with connect(self.settings) as connection:
                connection.execute("BEGIN")
                owner = require_family_owner(
                    connection, self.settings, self.identities, session, child_id, self.clock()
                )
                saved = load_operation(connection, owner, operation_id)
                if saved is None:
                    raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前主监护人可读取的家庭邀请撤回操作")
                return saved.operation
        except sqlite3.Error:
            raise unavailable() from None
