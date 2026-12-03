import hashlib
import hmac
import sqlite3
from datetime import datetime
from uuid import uuid4

from pydantic import TypeAdapter

from shenban.product.access import ProductAccess
from shenban.product.children.onboarding.service import require_key
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession, IdentityView, Role
from shenban.product.invitations.keys import InvitationKeys
from shenban.product.organizations.invitations.acceptance_reads import stored_acceptance
from shenban.product.organizations.invitations.evidence import consume_evidence, query_for, verify_evidence
from shenban.product.organizations.invitations.inviter import assignment, inviter_state, ready
from shenban.product.organizations.invitations.models import (
    AcceptInvitation,
    InvitationAccepted,
    MemberInvitationContext,
    StoredInvitationEvidence,
)
from shenban.product.organizations.invitations.policy import MemberInvitationAuthority, policy_digest
from shenban.product.organizations.invitations.store import InvitationRecord, audit, operation_id, read_invitation


class MemberInvitationAcceptor:
    def __init__(self, access: ProductAccess) -> None:
        self.settings, self.clock, self.identities = access.settings, access.clock, access.identities
        self.policies = MemberInvitationAuthority(self.settings, self.clock)

    @staticmethod
    def token(record: InvitationRecord, value: str) -> None:
        digest = InvitationKeys.token_digest(value)
        if not hmac.compare_digest(digest.encode(), record.token_digest.encode()):
            raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可接受的机构邀请")

    def recipient(self, identity: IdentityView, record: InvitationRecord, now: datetime) -> None:
        if Role.CHILD in identity.roles:
            raise ProductError(403, "GRANT_DENIED", "儿童受限账号不能接受机构成员邀请")
        if record.view.data_origin == "synthetic":
            if not self.settings.allow_synthetic_data or identity.identity_provider != "local_research":
                raise ProductError(403, "GRANT_DENIED", "本机测试邀请不能用于当前身份")
        elif (
            identity.identity_provider == "local_research"
            or identity.verified_at is None
            or identity.verified_at.tzinfo is None
            or identity.verified_at.utcoffset() is None
            or identity.verified_at > now
        ):
            raise ProductError(403, "GRANT_DENIED", "请先完成正式账号身份验证")

    def cached(
        self,
        connection: sqlite3.Connection,
        identity: IdentityView,
        record: InvitationRecord,
        key_digest: str,
        request_digest: str,
        key: str,
        now: datetime,
    ) -> InvitationAccepted | None:
        row = connection.execute(
            "SELECT request_digest, operation_id, resource_id FROM product_member_invitation_operations "
            "WHERE actor_id = ? AND org_id = ? AND kind = 'accept' AND key_digest = ?",
            (identity.user_id, record.view.target_id, key_digest),
        ).fetchone()
        if row is not None:
            if row[0] != request_digest or row[2] != record.view.invitation_id:
                raise ProductError(409, "IDEMPOTENCY_MISMATCH", "原提交标识已用于不同的接受内容")
            return stored_acceptance(
                connection, identity, record.view.invitation_id, str(row[1]), self.settings.allow_synthetic_data
            )
        if record.view.status == "accepted":
            if record.view.accepted_by != identity.user_id:
                raise ProductError(403, "GRANT_DENIED", "当前邀请不能由此账号重复接受")
            row = connection.execute(
                "SELECT operation_id FROM product_member_invitation_operations "
                "WHERE actor_id = ? AND org_id = ? AND resource_id = ? AND kind = 'accept' "
                "ORDER BY created_at,operation_id LIMIT 1",
                (identity.user_id, record.view.target_id, record.view.invitation_id),
            ).fetchone()
            if row is None:
                raise ProductError(409, "STATE_TRANSITION_INVALID", "接受回执需要核对，请联系管理员")
            original = stored_acceptance(
                connection, identity, record.view.invitation_id, str(row[0]), self.settings.allow_synthetic_data
            )
            repeated = original.model_copy(update={"operation_id": operation_id(key)})
            try:
                connection.execute(
                    "INSERT INTO product_member_invitation_operations VALUES (?, ?, 'accept', ?, ?, ?, ?, ?, ?)",
                    (
                        identity.user_id,
                        record.view.target_id,
                        record.view.invitation_id,
                        repeated.operation_id,
                        key_digest,
                        request_digest,
                        repeated.model_dump_json(by_alias=True),
                        now.timestamp(),
                    ),
                )
            except sqlite3.IntegrityError:
                raise ProductError(409, "IDEMPOTENCY_MISMATCH", "原提交标识已用于其他机构操作") from None
            return repeated
        return None

    def accept(
        self, session: ActiveSession, invitation_id: str, body: AcceptInvitation, key: str | None, request_id: str
    ) -> InvitationAccepted:
        key = require_key(key)
        key_digest = hashlib.sha256(key.encode()).hexdigest()
        with connect(self.settings) as connection:
            connection.execute("BEGIN IMMEDIATE")
            now = self.clock()
            identity = self.identities.current_identity(connection, session, now)
            record = read_invitation(connection, invitation_id)
            self.token(record, body.token)
            self.recipient(identity, record, now)
            keys = InvitationKeys(self.settings, data_origin=record.view.data_origin)
            request_digest = keys.request(invitation_id + "/" + body.model_dump_json(by_alias=True))
            cached = self.cached(connection, identity, record, key_digest, request_digest, key, now)
            if cached is not None:
                return cached
            ready(record, now)
            inviter, member = inviter_state(connection, record, self.identities, now)
        context = self.policies.context(inviter, member, record.view.data_origin)
        if (
            context.policy.policy_version != record.view.policy_version
            or policy_digest(context.policy) != record.policy_digest
        ):
            raise ProductError(409, "STATE_TRANSITION_INVALID", "机构权限政策已有变化，请联系管理员重新邀请")
        self.policies.authorize(context, assignment(record.view), self.clock())
        query = query_for(identity, record, body.identity_proof_ref)
        try:
            evidence = verify_evidence(self.settings, query, identity, record, self.clock)
        except ProductError:
            with connect(self.settings) as connection:
                connection.execute("BEGIN IMMEDIATE")
                fresh = self.identities.current_identity(connection, session, self.clock())
                latest = read_invitation(connection, invitation_id)
                self.token(latest, body.token)
                self.recipient(fresh, latest, self.clock())
                cached = self.cached(connection, fresh, latest, key_digest, request_digest, key, self.clock())
                if cached is not None:
                    return cached
            raise
        return self.commit(
            session, record, identity, inviter, context, evidence, body, key, key_digest, request_digest, request_id
        )

    def commit(
        self,
        session: ActiveSession,
        snapshot: InvitationRecord,
        identity: IdentityView,
        inviter: IdentityView,
        context: MemberInvitationContext,
        evidence: StoredInvitationEvidence,
        body: AcceptInvitation,
        key: str,
        key_digest: str,
        request_digest: str,
        request_id: str,
    ) -> InvitationAccepted:
        try:
            with connect(self.settings) as connection:
                connection.execute("BEGIN IMMEDIATE")
                now = self.clock()
                fresh = self.identities.current_identity(connection, session, now)
                record = read_invitation(connection, snapshot.view.invitation_id)
                self.token(record, body.token)
                self.recipient(fresh, record, now)
                cached = self.cached(connection, fresh, record, key_digest, request_digest, key, now)
                if cached is not None:
                    return cached
                ready(record, now)
                if record.view.revision != snapshot.view.revision or fresh.verified_at != identity.verified_at:
                    raise ProductError(
                        409,
                        "REVISION_CONFLICT",
                        "邀请或账号核验状态已有变化，请重新读取",
                        current_revision=record.view.revision,
                    )
                current_inviter, _ = inviter_state(connection, record, self.identities, now)
                if current_inviter.verified_at != inviter.verified_at:
                    raise ProductError(409, "STATE_TRANSITION_INVALID", "邀请发起方核验状态已有变化，请联系管理员")
                self.policies.authorize(context, assignment(record.view), now)
                if (
                    connection.execute(
                        "SELECT 1 FROM product_memberships WHERE user_id = ? AND org_id = ?",
                        (fresh.user_id, record.view.target_id),
                    ).fetchone()
                    is not None
                ):
                    raise ProductError(
                        409, "STATE_TRANSITION_INVALID", "当前账号已有机构成员记录，请通过成员权限变更处理"
                    )
                consume_evidence(connection, evidence, now)
                membership_id, operation = str(uuid4()), operation_id(key)
                lists = TypeAdapter(tuple[str, ...])
                connection.execute(
                    "INSERT INTO product_memberships "
                    "(membership_id, user_id, org_id, role, resources_json, actions_json, status, expires_at, "
                    "revision, "
                    "created_at, updated_at, created_by, activated_at, activation_kind, activation_ref) "
                    "VALUES (?, ?, ?, ?, ?, ?, 'active', ?, 1, ?, ?, ?, ?, 'accepted_invitation', ?)",
                    (
                        membership_id,
                        fresh.user_id,
                        record.view.target_id,
                        record.view.role,
                        lists.dump_json(record.view.resource_ids).decode(),
                        lists.dump_json(record.view.scopes).decode(),
                        record.view.member_expires_at.timestamp(),
                        now.timestamp(),
                        now.timestamp(),
                        fresh.user_id,
                        now.timestamp(),
                        record.view.invitation_id,
                    ),
                )
                changed = connection.execute(
                    "UPDATE product_member_invitations SET status = 'accepted', accepted_by = ?, membership_id = ?, "
                    "accepted_at = ?, revision = revision + 1, updated_at = ? WHERE invitation_id = ? "
                    "AND status = 'invited' AND revision = ? AND expires_at > ?",
                    (
                        fresh.user_id,
                        membership_id,
                        now.timestamp(),
                        now.timestamp(),
                        record.view.invitation_id,
                        record.view.revision,
                        now.timestamp(),
                    ),
                )
                if changed.rowcount != 1:
                    raise ProductError(409, "REVISION_CONFLICT", "邀请已变化，请重新读取当前结果")
                result = InvitationAccepted(
                    invitation_id=record.view.invitation_id,
                    membership_id=membership_id,
                    target_id=record.view.target_id,
                    accepted_by=fresh.user_id,
                    accepted_at=now,
                    operation_id=operation,
                    invitation_revision=record.view.revision + 1,
                    data_origin=record.view.data_origin,
                )
                audit(
                    connection,
                    fresh.user_id,
                    record.view.target_id,
                    record.view.invitation_id,
                    "member_invitation.accepted",
                    ("status", "acceptedBy", "membershipId"),
                    result.invitation_revision,
                    request_id,
                    now,
                )
                audit(
                    connection,
                    fresh.user_id,
                    record.view.target_id,
                    membership_id,
                    "membership.accepted",
                    ("role", "resources", "actions", "expiresAt", "status", "activationRef"),
                    1,
                    request_id,
                    now,
                    resource_type="membership",
                )
                connection.execute(
                    "INSERT INTO product_member_invitation_operations VALUES (?, ?, 'accept', ?, ?, ?, ?, ?, ?)",
                    (
                        fresh.user_id,
                        record.view.target_id,
                        record.view.invitation_id,
                        operation,
                        key_digest,
                        request_digest,
                        result.model_dump_json(by_alias=True),
                        now.timestamp(),
                    ),
                )
                return result
        except sqlite3.IntegrityError:
            raise ProductError(409, "STATE_TRANSITION_INVALID", "成员或邀请已经变化，请先查询当前结果") from None
