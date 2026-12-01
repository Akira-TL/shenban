import sqlite3
from datetime import datetime

from shenban.product.access import ProductAccess
from shenban.product.children.onboarding.service import require_key
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest
from shenban.product.organizations.access import OrganizationAccess
from shenban.product.organizations.invitations.models import InvitationAssignment, MemberInvitationContext
from shenban.product.organizations.invitations.policy import MemberInvitationAuthority
from shenban.product.organizations.invitations.store import capture_policy, operation_id
from shenban.product.organizations.members.models import MemberView
from shenban.product.organizations.mutations.models import MemberMutationOperation, MutationScope, PatchMember
from shenban.product.organizations.mutations.policy import plan_mutation, require_activation
from shenban.product.organizations.mutations.schema import SCHEMA
from shenban.product.organizations.mutations.store import (
    apply_mutation,
    origin_allowed,
    read_member,
    require_invitation_store,
    stored_operation,
)


class MemberMutations:
    def __init__(self, access: ProductAccess) -> None:
        self.settings, self.clock, self.identities = access.settings, access.clock, access.identities
        self.authority = OrganizationAccess(self.identities)
        self.policies = MemberInvitationAuthority(self.settings, self.clock)
        with connect(self.settings) as connection:
            connection.executescript(SCHEMA)

    def member(self, session: ActiveSession, org_id: str, membership_id: str) -> MemberView:
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            now = self.clock()
            member = self.authority.require(connection, session, now, "members.read", org_id)
            target = read_member(connection, member.org_id, membership_id, now)
            origin_allowed(self.settings, target.data_origin)
            return target.view

    def operation(self, session: ActiveSession, org_id: str, operation_id: str) -> MemberMutationOperation:
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            identity = self.identities.current_identity(connection, session, self.clock())
            self.authority.require(connection, session, self.clock(), "members.read", org_id)
            snapshot = stored_operation(connection, self.settings, identity.user_id, org_id, operation_id=operation_id)
            if snapshot is None:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前账号可读取的成员操作")
            return snapshot

    def scope(
        self, connection: sqlite3.Connection, session: ActiveSession, org_id: str, membership_id: str, now: datetime
    ) -> MutationScope:
        identity = self.identities.current_identity(connection, session, now)
        member = self.authority.require(connection, session, now, "members.update", org_id)
        target = read_member(connection, member.org_id, membership_id, now)
        origin_allowed(self.settings, target.data_origin)
        require_invitation_store(connection)
        require_activation(connection, target, now)
        return MutationScope(identity=identity, member=member, target=target)

    def cached(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        org_id: str,
        membership_id: str,
        key_digest: str,
        digest: str,
    ) -> MemberMutationOperation | None:
        identity = self.identities.current_identity(connection, session, self.clock())
        snapshot = stored_operation(
            connection,
            self.settings,
            identity.user_id,
            org_id,
            key_digest=key_digest,
            request_digest=digest,
            membership_id=membership_id,
        )
        if snapshot is not None:
            self.authority.require(connection, session, self.clock(), "members.read", org_id)
        return snapshot

    def mutate(
        self,
        session: ActiveSession,
        org_id: str,
        membership_id: str,
        body: PatchMember,
        key: str | None,
        request_id: str,
    ) -> MemberMutationOperation:
        key = require_key(key)
        key_digest = secret_digest(key)
        digest = secret_digest(membership_id + "/" + body.model_dump_json(by_alias=True, exclude_unset=True))
        try:
            return self.change(session, org_id, membership_id, body, key, key_digest, digest, request_id)
        except sqlite3.IntegrityError:
            raise ProductError(409, "STATE_TRANSITION_INVALID", "成员或提交标识已有变化，请先读取实际结果") from None
        except sqlite3.OperationalError:
            raise ProductError(
                503, "SERVICE_UNAVAILABLE", "成员存储暂不可用，请使用原提交标识重试", retryable=True
            ) from None

    def change(
        self,
        session: ActiveSession,
        org_id: str,
        membership_id: str,
        body: PatchMember,
        key: str,
        key_digest: str,
        digest: str,
        request_id: str,
    ) -> MemberMutationOperation:
        with connect(self.settings) as connection:
            connection.execute("BEGIN IMMEDIATE")
            cached = self.cached(connection, session, org_id, membership_id, key_digest, digest)
            if cached is not None:
                return cached
            now = self.clock()
            snapshot = self.scope(connection, session, org_id, membership_id, now)
            plan = plan_mutation(snapshot.target, body, snapshot.identity.user_id, now)
            if plan.reduction:
                return apply_mutation(
                    connection,
                    snapshot.target,
                    plan,
                    snapshot.identity.user_id,
                    operation_id(key),
                    key_digest,
                    digest,
                    request_id,
                    now,
                    None,
                )
        try:
            context = self.policies.context(snapshot.identity, snapshot.member, snapshot.target.data_origin)
            self.policies.authorize(context, self.assignment(plan.after), self.clock())
        except ProductError:
            with connect(self.settings) as connection:
                connection.execute("BEGIN")
                cached = self.cached(connection, session, org_id, membership_id, key_digest, digest)
                if cached is not None:
                    return cached
            raise
        with connect(self.settings) as connection:
            connection.execute("BEGIN IMMEDIATE")
            cached = self.cached(connection, session, org_id, membership_id, key_digest, digest)
            if cached is not None:
                return cached
            now = self.clock()
            current = self.scope(connection, session, org_id, membership_id, now)
            plan = plan_mutation(current.target, body, current.identity.user_id, now)
            self.revalidate(snapshot, current, context)
            self.policies.authorize(context, self.assignment(plan.after), now)
            capture_policy(connection, context.policy, now)
            return apply_mutation(
                connection,
                current.target,
                plan,
                current.identity.user_id,
                operation_id(key),
                key_digest,
                digest,
                request_id,
                now,
                context.policy.policy_version,
            )

    @staticmethod
    def assignment(value: InvitationAssignment) -> InvitationAssignment:
        return InvitationAssignment(
            role=value.role, resource_ids=value.resource_ids, actions=value.actions, expires_at=value.expires_at
        )

    @staticmethod
    def revalidate(snapshot: MutationScope, current: MutationScope, context: MemberInvitationContext) -> None:
        if snapshot.member != current.member:
            raise ProductError(
                409,
                "REVISION_CONFLICT",
                "操作者的机构权限已有变化，请重新读取",
                current_revision=current.member.revision,
            )
        if (
            snapshot.target != current.target
            or snapshot.identity.identity_provider != current.identity.identity_provider
            or snapshot.identity.identity_subject != current.identity.identity_subject
            or snapshot.identity.verified_at != current.identity.verified_at
            or str(context.org_id) != current.member.org_id
            or str(context.membership_id) != current.member.membership_id
            or context.membership_revision != current.member.revision
            or context.policy.data_origin != current.target.data_origin
        ):
            raise ProductError(409, "STATE_TRANSITION_INVALID", "成员、机构来源或身份核验已有变化，请重新读取")
