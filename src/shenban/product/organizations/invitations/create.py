import hashlib
import sqlite3
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urlencode
from uuid import uuid4

from pydantic import TypeAdapter

from shenban.product.access import ProductAccess
from shenban.product.children.onboarding.service import require_key
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession, IdentityView, MembershipView
from shenban.product.invitations.keys import InvitationKeys
from shenban.product.organizations.access import OrganizationAccess
from shenban.product.organizations.invitations.models import (
    CreatedMemberInvitation,
    CreateMemberInvitation,
    MemberInvitation,
)
from shenban.product.organizations.invitations.policy import MemberInvitationAuthority
from shenban.product.organizations.invitations.schema import SCHEMA
from shenban.product.organizations.invitations.store import (
    InvitationRecord,
    audit,
    capture_policy,
    current_view,
    operation_id,
    read_invitation,
)


@dataclass(frozen=True)
class InvitationCreation:
    result: CreatedMemberInvitation
    operation_id: str


class MemberInvitationCreator:
    def __init__(self, access: ProductAccess) -> None:
        self.settings, self.clock, self.identities = access.settings, access.clock, access.identities
        self.authority = OrganizationAccess(self.identities)
        self.policies = MemberInvitationAuthority(self.settings, self.clock)
        with connect(self.settings) as connection:
            connection.executescript(SCHEMA)

    def result(
        self,
        view: MemberInvitation,
        keys: InvitationKeys,
        operation: str,
        *,
        record: InvitationRecord,
        member: MembershipView,
        identity: IdentityView,
    ) -> InvitationCreation:
        active = current_view(record.view, self.clock())
        path = None
        if (
            active.status == "invited"
            and view.data_origin == "synthetic"
            and record.inviter_membership_id == member.membership_id
            and record.inviter_membership_revision == member.revision
            and record.inviter_provider == identity.identity_provider
            and record.inviter_subject == identity.identity_subject
        ):
            path = "/invitations/accept#" + urlencode(
                {"invitationId": view.invitation_id, "token": keys.token(view.invitation_id)}
            )
        result = CreatedMemberInvitation(**view.model_dump(), acceptance_path=path, delivery_status="not_sent")
        return InvitationCreation(result, operation)

    def cached(
        self, connection: sqlite3.Connection, actor_id: str, org_id: str, key_digest: str, request_digest: str
    ) -> tuple[MemberInvitation, str] | None:
        row = connection.execute(
            "SELECT request_digest, result_json, operation_id FROM product_member_invitation_operations "
            "WHERE actor_id = ? AND org_id = ? AND kind = 'create' AND key_digest = ?",
            (actor_id, org_id, key_digest),
        ).fetchone()
        if row is None:
            return None
        if row[0] != request_digest:
            raise ProductError(409, "IDEMPOTENCY_MISMATCH", "原提交标识已用于不同的邀请内容")
        return MemberInvitation.model_validate_json(row[1]), str(row[2])

    def create(
        self, session: ActiveSession, org_id: str | None, body: CreateMemberInvitation, key: str | None, request_id: str
    ) -> InvitationCreation:
        key = require_key(key)
        key_digest = hashlib.sha256(key.encode()).hexdigest()
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            member = self.authority.require(connection, session, self.clock(), "members.invite", org_id)
            identity = self.identities.identity(connection, session.identity.user_id, now=self.clock())
            origin_row = connection.execute(
                "SELECT data_origin FROM product_organizations WHERE org_id = ?", (member.org_id,)
            ).fetchone()
            origin = origin_row[0]
            keys = InvitationKeys(self.settings, data_origin=origin)
            digest = keys.request(body.model_dump_json(by_alias=True))
            cached = self.cached(connection, identity.user_id, member.org_id, key_digest, digest)
            if cached is not None:
                view, operation = cached
                return self.result(
                    view,
                    keys,
                    operation,
                    record=read_invitation(connection, view.invitation_id, org_id=member.org_id),
                    member=member,
                    identity=identity,
                )
        context = self.policies.context(identity, member, origin)
        self.policies.authorize(context, body, self.clock())
        recipient_hash = keys.recipient(member.org_id, body.invitee_contact)
        prepared = self.policies.prepare(identity, context, body, recipient_hash, digest)
        try:
            with connect(self.settings) as connection:
                connection.execute("BEGIN IMMEDIATE")
                now = self.clock()
                current = self.authority.require(connection, session, now, "members.invite", member.org_id)
                cached = self.cached(connection, identity.user_id, member.org_id, key_digest, digest)
                if cached is not None:
                    view, operation = cached
                    return self.result(
                        view,
                        keys,
                        operation,
                        record=read_invitation(connection, view.invitation_id, org_id=member.org_id),
                        member=current,
                        identity=identity,
                    )
                if current != member:
                    raise ProductError(
                        409,
                        "REVISION_CONFLICT",
                        "机构权限已有变化，请重新读取后发起邀请",
                        current_revision=current.revision,
                    )
                latest_origin = connection.execute(
                    "SELECT data_origin FROM product_organizations WHERE org_id = ?", (member.org_id,)
                ).fetchone()
                if latest_origin is None or latest_origin[0] != origin:
                    raise ProductError(409, "STATE_TRANSITION_INVALID", "机构资料来源已有变化，请重新读取后发起邀请")
                latest_identity = self.identities.identity(connection, session.identity.user_id, now=now)
                if latest_identity.verified_at != identity.verified_at or (
                    latest_identity.verified_at is not None and latest_identity.verified_at > now
                ):
                    raise ProductError(403, "GRANT_DENIED", "账号核验状态已有变化，请重新核对后邀请")
                self.policies.authorize(context, body, now)
                if prepared.data_origin == "synthetic":
                    self.policies.validate_local_recipient(connection, prepared, keys)
                digest_policy = capture_policy(connection, context.policy, now)
                expired = connection.execute(
                    "SELECT invitation_id, revision FROM product_member_invitations "
                    "WHERE org_id = ? AND invitee_identity_hash = ? AND status = 'invited' AND expires_at <= ?",
                    (member.org_id, recipient_hash, now.timestamp()),
                ).fetchall()
                for invitation_id, revision in expired:
                    connection.execute(
                        "UPDATE product_member_invitations SET status = 'expired', "
                        "revision = revision + 1, updated_at = ? WHERE invitation_id = ?",
                        (now.timestamp(), invitation_id),
                    )
                    audit(
                        connection,
                        identity.user_id,
                        member.org_id,
                        invitation_id,
                        "member_invitation.expired",
                        ("status",),
                        revision + 1,
                        request_id,
                        now,
                    )
                invitation_id, operation = str(uuid4()), operation_id(key)
                lifetime = context.policy.invitation_lifetime_seconds
                deadline = body.expires_at
                if lifetime is not None and lifetime < (body.expires_at - now).total_seconds():
                    deadline = now + timedelta(seconds=lifetime)
                lists = TypeAdapter(tuple[str, ...])
                connection.execute(
                    "INSERT INTO product_member_invitations "
                    "(invitation_id, org_id, inviter_id, inviter_provider, inviter_subject, inviter_membership_id, "
                    "inviter_membership_revision, invitee_identity_hash, recipient_ref, name, role, "
                    "resources_json, actions_json, expires_at, member_expires_at, status, revision, "
                    "policy_version, policy_digest, token_digest, data_origin, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'invited', 1, ?, ?, ?, ?, ?, ?)",
                    (
                        invitation_id,
                        member.org_id,
                        identity.user_id,
                        identity.identity_provider,
                        identity.identity_subject,
                        member.membership_id,
                        member.revision,
                        recipient_hash,
                        prepared.recipient_ref,
                        body.name,
                        body.role,
                        lists.dump_json(tuple(str(value) for value in body.resource_ids)).decode(),
                        lists.dump_json(body.actions).decode(),
                        deadline.timestamp(),
                        body.expires_at.timestamp(),
                        context.policy.policy_version,
                        digest_policy,
                        keys.token_digest(keys.token(invitation_id)),
                        context.policy.data_origin,
                        now.timestamp(),
                        now.timestamp(),
                    ),
                )
                record = read_invitation(connection, invitation_id, org_id=member.org_id)
                view = record.view
                audit(
                    connection,
                    identity.user_id,
                    member.org_id,
                    invitation_id,
                    "member_invitation.created",
                    ("role", "resources", "actions", "expiresAt", "status"),
                    1,
                    request_id,
                    now,
                )
                connection.execute(
                    "INSERT INTO product_member_invitation_operations VALUES (?, ?, 'create', ?, ?, ?, ?, ?, ?)",
                    (
                        identity.user_id,
                        member.org_id,
                        invitation_id,
                        operation,
                        key_digest,
                        digest,
                        view.model_dump_json(by_alias=True),
                        now.timestamp(),
                    ),
                )
        except sqlite3.IntegrityError:
            raise ProductError(
                409, "STATE_TRANSITION_INVALID", "当前对象已有待接受邀请或提交状态已变化，请先核对现有邀请"
            ) from None
        return self.result(view, keys, operation, record=record, member=current, identity=latest_identity)
