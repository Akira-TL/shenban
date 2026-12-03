import hashlib
import sqlite3
from datetime import datetime
from uuid import UUID

from shenban.product.database import Clock, ProductSettings, connect
from shenban.product.errors import FieldError, ProductError
from shenban.product.identity.models import IdentityView, MembershipView, Role
from shenban.product.identity.store import IdentityStore
from shenban.product.invitations.keys import InvitationKeys
from shenban.product.organization_groups.store import organization_groups
from shenban.product.organizations.bootstrap import ADMIN_ACTIONS
from shenban.product.organizations.fixtures.store import current_fixture_policy, initialize_fixture_schema
from shenban.product.organizations.invitations.gateway import MemberGateway
from shenban.product.organizations.invitations.models import (
    AssignmentRule,
    CreateMemberInvitation,
    InvitationAssignment,
    MemberInvitationContext,
    MemberPolicy,
    MemberPolicyQuery,
    PreparedInvitee,
    PrepareInviteeQuery,
)
from shenban.product.organizations.members.models import MemberRole

ROLES: tuple[MemberRole, ...] = (
    "admin",
    "therapist",
    "teacher",
    "collaborator",
    "algorithm",
    "annotator",
    "support",
    "reviewer",
    "release_executor",
)


def policy_digest(policy: MemberPolicy) -> str:
    return hashlib.sha256(policy.model_dump_json(by_alias=True).encode()).hexdigest()


def default_synthetic_policy(org_id: str) -> MemberPolicy:
    return MemberPolicy(
        available=True,
        org_id=UUID(org_id),
        data_origin="synthetic",
        policy_version="synthetic-member-policy-20261201-v1",
        provisional=True,
        invitation_lifetime_seconds=1800,
        rules=tuple(
            AssignmentRule(role=role, actions=ADMIN_ACTIONS if role == "admin" else (), maximum_duration_seconds=None)
            for role in ROLES
        ),
    )


class MemberInvitationAuthority:
    def __init__(self, settings: ProductSettings, clock: Clock) -> None:
        self.settings, self.clock = settings, clock
        self.gateway = MemberGateway(settings)
        self.identities = IdentityStore(settings)
        if settings.allow_synthetic_data:
            initialize_fixture_schema(settings)

    @staticmethod
    def denied() -> ProductError:
        return ProductError(403, "GRANT_DENIED", "所选角色、动作或资源不在当前可授予范围")

    def _organization_resources(self, org_id: UUID) -> tuple[UUID, ...]:
        with connect(self.settings) as connection:
            groups = organization_groups(connection, str(org_id), (str(org_id),))
        return (org_id, *sorted(item.group_id for item in groups))

    def context(self, identity: IdentityView, member: MembershipView, origin: str) -> MemberInvitationContext:
        if (
            origin == "synthetic"
            and self.settings.allow_synthetic_data
            and identity.identity_provider == "local_research"
        ):
            policy = current_fixture_policy(self.settings, member.org_id) or default_synthetic_policy(member.org_id)
            return MemberInvitationContext(
                org_id=UUID(member.org_id),
                membership_id=UUID(member.membership_id),
                membership_revision=member.revision,
                policy=policy,
                resource_ids=self._organization_resources(UUID(member.org_id)),
            )
        if (
            origin != "real"
            or identity.identity_provider == "local_research"
            or identity.verified_at is None
            or identity.verified_at.tzinfo is None
            or identity.verified_at.utcoffset() is None
        ):
            raise ProductError(503, "SERVICE_UNAVAILABLE", "机构邀请需要有效身份及获准权限政策，请联系管理员")
        context = self.gateway.context(
            MemberPolicyQuery(
                identity_provider=identity.identity_provider,
                identity_subject=identity.identity_subject,
                org_id=UUID(member.org_id),
                membership_id=UUID(member.membership_id),
                membership_revision=member.revision,
            )
        )
        policy = context.policy
        if (
            str(context.org_id) != member.org_id
            or str(context.membership_id) != member.membership_id
            or context.membership_revision != member.revision
            or policy.data_origin != "real"
            or not policy.available
            or policy.provisional
            or not policy.approval_ref
            or not policy.approval_ref.strip()
            or policy.approved_at is None
            or policy.approved_at > self.clock()
            or identity.verified_at > self.clock()
        ):
            raise ProductError(503, "SERVICE_UNAVAILABLE", "机构权限政策或身份状态尚未满足要求，请联系管理员")
        self.validate(policy, member.org_id)
        resources = set(self._organization_resources(context.org_id))
        return context.model_copy(
            update={"resource_ids": tuple(item for item in context.resource_ids if item in resources)}
        )

    @staticmethod
    def validate(policy: MemberPolicy, org_id: str) -> None:
        if (
            not policy.available
            or not policy.policy_version
            or not policy.policy_version.strip()
            or str(policy.org_id) != org_id
            or len({rule.role for rule in policy.rules}) != len(policy.rules)
        ):
            raise ProductError(503, "SERVICE_UNAVAILABLE", "机构权限政策暂不可用，请联系管理员")

    def authorize(
        self, context: MemberInvitationContext, body: CreateMemberInvitation | InvitationAssignment, now: datetime
    ) -> None:
        self.validate(context.policy, str(context.org_id))
        if context.policy.data_origin == "synthetic":
            if not self.settings.allow_synthetic_data:
                raise self.denied()
            current = current_fixture_policy(self.settings, str(context.org_id)) or default_synthetic_policy(
                str(context.org_id)
            )
            if context.policy != current:
                raise ProductError(409, "STATE_TRANSITION_INVALID", "机构权限政策已有变化，请重新读取后提交")
        rule = next((rule for rule in context.policy.rules if rule.role == body.role), None)
        if rule is None or not set(body.actions) <= set(rule.actions):
            raise self.denied()
        resources = set(body.resource_ids)
        if not resources <= (set(context.resource_ids) & set(self._organization_resources(context.org_id))):
            raise self.denied()
        if body.expires_at <= now or (
            rule.maximum_duration_seconds is not None
            and (body.expires_at - now).total_seconds() > rule.maximum_duration_seconds
        ):
            raise ProductError(
                422,
                "VALIDATION_FAILED",
                "成员有效期不在当前可授予范围",
                (FieldError(field="expiresAt", code="INVALID_FIELD", message="请核对成员有效期"),),
            )

    def prepare(
        self,
        identity: IdentityView,
        context: MemberInvitationContext,
        body: CreateMemberInvitation,
        recipient_hash: str,
        request_digest: str,
    ) -> PreparedInvitee:
        if context.policy.data_origin == "synthetic":
            prefix = "local_research:"
            try:
                if not body.invitee_contact.startswith(prefix):
                    raise ValueError
                user_id = str(UUID(body.invitee_contact.removeprefix(prefix)))
            except ValueError:
                raise ProductError(
                    422,
                    "VALIDATION_FAILED",
                    "本机测试需选择已签发的虚构账号",
                    (FieldError(field="inviteeContact", code="INVALID_FIELD", message="请核对测试收件账号"),),
                ) from None
            return PreparedInvitee(
                org_id=context.org_id,
                invitee_identity_hash=recipient_hash,
                recipient_ref=user_id,
                data_origin="synthetic",
            )
        value = self.gateway.prepare(
            PrepareInviteeQuery(
                identity_provider=identity.identity_provider,
                identity_subject=identity.identity_subject,
                org_id=context.org_id,
                membership_id=context.membership_id,
                membership_revision=context.membership_revision,
                invitee_contact=body.invitee_contact,
                invitee_identity_hash=recipient_hash,
                policy_version=context.policy.policy_version or "",
                request_digest=request_digest,
            )
        )
        if (
            value.org_id != context.org_id
            or value.invitee_identity_hash != recipient_hash
            or value.data_origin != "real"
        ):
            raise self.denied()
        return value

    def validate_local_recipient(
        self, connection: sqlite3.Connection, prepared: PreparedInvitee, keys: InvitationKeys
    ) -> None:
        try:
            identity = self.identities.identity(connection, prepared.recipient_ref, now=self.clock())
        except ProductError:
            raise self.denied() from None
        if identity.identity_provider != "local_research" or Role.CHILD in identity.roles:
            raise self.denied()
        if keys.recipient(str(prepared.org_id), f"local_research:{identity.user_id}") != prepared.invitee_identity_hash:
            raise self.denied()
