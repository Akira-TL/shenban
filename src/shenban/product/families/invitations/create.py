import hashlib
import hmac
import sqlite3
from urllib.parse import urlencode
from uuid import uuid4

from pydantic import TypeAdapter

from shenban.product.access import ProductAccess
from shenban.product.children.onboarding.service import require_key
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.families.invitations.models import FamilyInvitationAssignment, FamilyInvitationContext
from shenban.product.families.invitations.ownership import (
    FamilyInvitationOwner,
    require_family_owner,
    require_record_owner,
    signing_keys,
)
from shenban.product.families.invitations.policy import FamilyInvitationAuthority, policy_digest
from shenban.product.families.invitations.resources import (
    CreatedFamilyInvitation,
    CreateFamilyInvitation,
    FamilyInvitationCreation,
    FamilyInvitationRecord,
    FamilyInvitationView,
    current_view,
    operation_view,
)
from shenban.product.families.invitations.schema import audit_event, capture_policy, initialize, read_record
from shenban.product.identity.models import ActiveSession
from shenban.product.invitations.keys import InvitationKeys
from shenban.product.organizations.invitations.store import operation_id


class FamilyInvitationCreator:
    def __init__(self, access: ProductAccess) -> None:
        self.settings, self.clock, self.identities = access.settings, access.clock, access.identities
        self.authority = FamilyInvitationAuthority(self.settings, self.clock)
        initialize(access.settings)

    def owner(self, connection: sqlite3.Connection, session: ActiveSession, child_id: str) -> FamilyInvitationOwner:
        return require_family_owner(connection, self.settings, self.identities, session, child_id, self.clock())

    def result(
        self,
        snapshot: FamilyInvitationView,
        operation: str,
        record: FamilyInvitationRecord,
        owner: FamilyInvitationOwner,
        keys: InvitationKeys,
    ) -> FamilyInvitationCreation:
        active = current_view(record, self.clock(), record.prepared.binding.owner == owner.binding)
        path = None
        if active.effective_status == "invited":
            token = keys.token(snapshot.invitation_id)
            if hmac.compare_digest(record.token_digest, keys.token_digest(token)):
                path = "/invitations/accept#" + urlencode({"invitationId": snapshot.invitation_id, "token": token})
        return FamilyInvitationCreation(
            CreatedFamilyInvitation(**snapshot.model_dump(), acceptance_path=path, delivery_status="not_sent"),
            operation,
        )

    def cached(
        self,
        connection: sqlite3.Connection,
        owner: FamilyInvitationOwner,
        key_digest: str,
        request_digest: str,
    ) -> tuple[FamilyInvitationView, str, FamilyInvitationRecord] | None:
        row = connection.execute(
            "SELECT request_digest, result_json, operation_id, resource_id, actor_id "
            "FROM product_family_invitation_operations "
            "WHERE actor_id = ? AND kind = 'create' AND key_digest = ?",
            (owner.identity.user_id, key_digest),
        ).fetchone()
        if row is None:
            return None
        if not hmac.compare_digest(str(row[0]).encode(), request_digest.encode()):
            raise ProductError(409, "IDEMPOTENCY_MISMATCH", "原提交标识已用于不同的家庭邀请内容")
        record = read_record(
            connection, str(row[3]), child_id=str(owner.binding.child_id), actor_id=owner.identity.user_id
        )
        require_record_owner(owner, record)
        snapshot = operation_view(str(row[1]), str(row[4]), record.view.policy_digest)
        if (
            snapshot.invitation_id,
            snapshot.child_id,
            snapshot.family_id,
            snapshot.inviter_id,
            snapshot.data_origin,
        ) != (
            record.view.invitation_id,
            record.view.child_id,
            record.view.family_id,
            record.view.inviter_id,
            record.view.data_origin,
        ):
            raise ProductError(503, "SERVICE_UNAVAILABLE", "家庭邀请原操作资料无法核对，请重新读取")
        if snapshot.created_by != record.view.created_by:
            raise ProductError(503, "SERVICE_UNAVAILABLE", "家庭邀请创建操作者事实无法核对，请重新读取")
        return snapshot, str(row[2]), record

    @staticmethod
    def require_policy_confirmation(body: CreateFamilyInvitation, context: FamilyInvitationContext) -> None:
        if body.policy_version != context.policy.policy_version or not hmac.compare_digest(
            body.policy_digest, policy_digest(context.policy)
        ):
            raise ProductError(409, "STATE_TRANSITION_INVALID", "家庭邀请政策或权限范围已变化，请重新核对后确认")

    @staticmethod
    def require_unused_id(connection: sqlite3.Connection, invitation_id: str) -> None:
        for table in ("product_family_invitations", "product_member_invitations"):
            if connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone():
                if connection.execute(f"SELECT 1 FROM {table} WHERE invitation_id = ?", (invitation_id,)).fetchone():
                    raise ProductError(409, "STATE_TRANSITION_INVALID", "邀请标识已有记录，请重新发起")

    def create(
        self, session: ActiveSession, body: CreateFamilyInvitation, key: str | None, request_id: str
    ) -> FamilyInvitationCreation:
        key = require_key(key)
        key_digest = hashlib.sha256(key.encode()).hexdigest()
        child_id = str(body.child_id)
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            owner = self.owner(connection, session, child_id)
            keys = signing_keys(self.settings, owner.binding.data_origin)
            digest = keys.request(
                "family-create-v1\0" + owner.identity.user_id + "\0" + body.model_dump_json(by_alias=True)
            )
            cached = self.cached(connection, owner, key_digest, digest)
            if cached:
                return self.result(*cached, owner, keys)
            invitation_id = uuid4()
            self.require_unused_id(connection, str(invitation_id))
        context = self.authority.context(owner.identity, owner.binding)
        self.require_policy_confirmation(body, context)
        assignment = FamilyInvitationAssignment(role=body.role, expires_at=body.expires_at)
        prepared = self.authority.prepare(
            owner.identity,
            owner.binding,
            context,
            assignment,
            body.invitee_contact,
            invitation_id=invitation_id,
            invitation_revision=1,
        )
        context = self.authority.context(owner.identity, owner.binding)
        self.require_policy_confirmation(body, context)
        try:
            with connect(self.settings) as connection:
                connection.execute("BEGIN IMMEDIATE")
                current = self.owner(connection, session, child_id)
                cached = self.cached(connection, current, key_digest, digest)
                if cached:
                    return self.result(*cached, current, keys)
                if (
                    current.binding != owner.binding
                    or current.identity.verified_at != owner.identity.verified_at
                    or current.timezone != owner.timezone
                ):
                    raise ProductError(409, "REVISION_CONFLICT", "家庭主监护事实已变化，请重新核对后邀请")
                rule = self.authority.authorize(current.identity, current.binding, context, assignment)
                self.require_policy_confirmation(body, context)
                now = self.clock()
                if (
                    prepared.binding.owner != current.binding
                    or prepared.binding.invitation_id != invitation_id
                    or prepared.binding.invitation_revision != 1
                    or prepared.binding.role != body.role
                    or prepared.binding.expires_at != body.expires_at
                    or prepared.binding.policy_version != body.policy_version
                    or prepared.binding.policy_digest != body.policy_digest
                    or not prepared.prepared_at <= now < prepared.valid_until
                ):
                    raise ProductError(403, "GRANT_DENIED", "家庭邀请准备已失效，请重新核对收件身份")
                self.require_unused_id(connection, str(invitation_id))
                policy = capture_policy(connection, str(current.binding.family_id), child_id, context.policy, now)
                expired = connection.execute(
                    "SELECT invitation_id FROM product_family_invitations "
                    "WHERE child_id = ? AND recipient_identity_hash = ? AND status = 'invited' AND expires_at <= ?",
                    (child_id, prepared.recipient_identity_hash, now.timestamp()),
                ).fetchall()
                for row in expired:
                    connection.execute(
                        "UPDATE product_family_invitations SET status = 'expired', revision = revision + 1, "
                        "updated_at = ? WHERE invitation_id = ?",
                        (now.timestamp(), str(row[0])),
                    )
                    expired_view = read_record(connection, str(row[0])).view
                    audit_event(
                        connection,
                        expired_view,
                        "family_invitation.expired",
                        request_id,
                        now,
                        actor_id=current.identity.user_id,
                    )
                connection.execute(
                    "INSERT INTO product_family_invitations "
                    "(invitation_id, family_id, child_id, inviter_id, created_by, recipient_identity_hash, "
                    "name, role, scopes_json, "
                    "expires_at, status, revision, policy_version, policy_digest, prepared_json, token_digest, "
                    "data_origin, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'invited', 1, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        str(invitation_id),
                        str(current.binding.family_id),
                        child_id,
                        current.identity.user_id,
                        current.identity.user_id,
                        prepared.recipient_identity_hash,
                        body.name,
                        body.role,
                        TypeAdapter(tuple[str, ...]).dump_json(rule.actions).decode(),
                        body.expires_at.timestamp(),
                        context.policy.policy_version,
                        policy,
                        prepared.model_dump_json(by_alias=True),
                        keys.token_digest(keys.token(str(invitation_id))),
                        current.binding.data_origin,
                        now.timestamp(),
                        now.timestamp(),
                    ),
                )
                record = read_record(connection, str(invitation_id))
                view = record.view
                audit_event(
                    connection, view, "family_invitation.created", request_id, now, actor_id=current.identity.user_id
                )
                operation = operation_id(key)
                connection.execute(
                    "INSERT INTO product_family_invitation_operations "
                    "(actor_id, child_id, kind, operation_id, resource_id, key_digest, request_digest, "
                    "result_json, created_at) "
                    "VALUES (?, ?, 'create', ?, ?, ?, ?, ?, ?)",
                    (
                        current.identity.user_id,
                        child_id,
                        operation,
                        view.invitation_id,
                        key_digest,
                        digest,
                        view.model_dump_json(by_alias=True),
                        now.timestamp(),
                    ),
                )
        except sqlite3.IntegrityError:
            raise ProductError(
                409, "STATE_TRANSITION_INVALID", "同一收件人已有待接受邀请或提交状态已变化，请重新读取"
            ) from None
        return self.result(view, operation, record, current, keys)
