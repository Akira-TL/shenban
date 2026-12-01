import hashlib
import hmac
from datetime import datetime
from uuid import UUID

from shenban.product.database import Clock, ProductSettings, utc_now
from shenban.product.errors import ProductError
from shenban.product.families.invitations.models import (
    CanonicalFamilyRecipient,
    DataOrigin,
    FamilyInvitationAssignment,
    FamilyInvitationBinding,
    FamilyInvitationContext,
    FamilyInvitationPolicy,
    FamilyOwnerBinding,
    FamilyPrepareQuery,
    FamilyRecipientReceipt,
    FamilyRoleRule,
    PreparedFamilyInvitee,
)
from shenban.product.gateway import GatewayTransport
from shenban.product.identity.models import IdentityView, Role
from shenban.product.invitations.keys import InvitationKeys
from shenban.product.organizations.invitations.models import clean_text


def unavailable() -> ProductError:
    return ProductError(
        503, "SERVICE_UNAVAILABLE", "家庭邀请的受信政策或验证服务尚未就绪，请联系服务负责人", retryable=True
    )


def denied() -> ProductError:
    return ProductError(403, "GRANT_DENIED", "家庭邀请身份或监护验证未通过，请重新核对当前邀请")


def family_keys(settings: ProductSettings, origin: DataOrigin) -> InvitationKeys:
    if not settings.guardian_gateway_url or not settings.guardian_gateway_token or not settings.invitation_signing_key:
        raise unavailable()
    keys = InvitationKeys(settings, data_origin=origin)
    keys.key()
    return keys


def policy_digest(policy: FamilyInvitationPolicy) -> str:
    return hashlib.sha256(policy.model_dump_json(by_alias=True).encode()).hexdigest()


def identity_hash(keys: InvitationKeys, owner: FamilyOwnerBinding, provider: str, subject: str) -> str:
    return keys.recipient(str(owner.family_id), f"family-identity-v1\0{owner.child_id}\0{provider}\0{subject}")


def validate_identity(identity: IdentityView, origin: DataOrigin, settings: ProductSettings, now: datetime) -> None:
    try:
        UUID(identity.user_id)
    except ValueError:
        raise denied() from None
    if identity.status != "active" or Role.CHILD in identity.roles:
        raise denied()
    if origin == "synthetic":
        if not settings.allow_synthetic_data or identity.identity_provider != "local_research":
            raise denied()
    elif (
        identity.identity_provider == "local_research"
        or identity.verified_at is None
        or identity.verified_at.tzinfo is None
        or identity.verified_at.utcoffset() is None
        or identity.verified_at > now
    ):
        raise denied()


def receipt_payload(prepared: PreparedFamilyInvitee) -> FamilyRecipientReceipt:
    return FamilyRecipientReceipt(
        binding=prepared.binding,
        request_digest=prepared.request_digest,
        recipient_ref=prepared.recipient_ref,
        recipient_identity_hash=prepared.recipient_identity_hash,
        prepared_at=prepared.prepared_at,
        valid_until=prepared.valid_until,
    )


class FamilyInvitationAuthority:
    def __init__(
        self, settings: ProductSettings, clock: Clock = utc_now, *, transport: GatewayTransport | None = None
    ) -> None:
        self.settings, self.clock = settings, clock
        self.transport = transport or GatewayTransport(
            settings.guardian_gateway_url, settings.guardian_gateway_token, failure=unavailable, denied=denied
        )

    def validate_owner(self, identity: IdentityView, owner: FamilyOwnerBinding, now: datetime) -> None:
        validate_identity(identity, owner.data_origin, self.settings, now)
        if (
            Role.GUARDIAN not in identity.roles
            or identity.user_id != str(owner.inviter_id)
            or identity.identity_provider != owner.identity_provider
            or identity.identity_subject != owner.identity_subject
            or owner.relationship_role != "primary"
            or owner.relationship_verified is not True
            or owner.relationship_revision < 1
        ):
            raise denied()

    def validate_context(
        self, identity: IdentityView, owner: FamilyOwnerBinding, context: FamilyInvitationContext, now: datetime
    ) -> None:
        self.validate_owner(identity, owner, now)
        family_keys(self.settings, owner.data_origin)
        policy = context.policy
        if (
            context.binding != owner
            or policy.data_origin != owner.data_origin
            or not policy.available
            or not policy.policy_version
            or policy.valid_until is None
            or policy.valid_until <= now
            or not policy.rules
            or len({rule.role for rule in policy.rules}) != len(policy.rules)
            or any(rule.role != "co_guardian" or "audio.read" in rule.actions for rule in policy.rules)
            or any(not set(rule.actions) <= set(context.assignable_actions) for rule in policy.rules)
            or (policy.approved_at is not None and policy.approved_at > now)
        ):
            raise unavailable()
        if owner.data_origin == "real" and (
            policy.provisional or not policy.approval_ref or policy.approved_at is None
        ):
            raise unavailable()

    def context(self, identity: IdentityView, owner: FamilyOwnerBinding) -> FamilyInvitationContext:
        self.validate_owner(identity, owner, self.clock())
        if not self.settings.guardian_gateway_url or not self.settings.guardian_gateway_token:
            raise unavailable()
        family_keys(self.settings, owner.data_origin)
        context = self.transport.post("families/context", owner, FamilyInvitationContext)
        self.validate_context(identity, owner, context, self.clock())
        return context

    def authorize(
        self,
        identity: IdentityView,
        owner: FamilyOwnerBinding,
        context: FamilyInvitationContext,
        assignment: FamilyInvitationAssignment,
    ) -> FamilyRoleRule:
        now = self.clock()
        self.validate_context(identity, owner, context, now)
        rule = next((rule for rule in context.policy.rules if rule.role == assignment.role), None)
        if rule is None:
            raise denied()
        if (
            assignment.expires_at <= now
            or context.policy.valid_until is None
            or assignment.expires_at > context.policy.valid_until
            or (assignment.expires_at - now).total_seconds() > rule.maximum_duration_seconds
        ):
            raise ProductError(422, "VALIDATION_FAILED", "家庭邀请有效期不在当前获准范围，请重新选择")
        return rule

    def prepare(
        self,
        identity: IdentityView,
        owner: FamilyOwnerBinding,
        context: FamilyInvitationContext,
        assignment: FamilyInvitationAssignment,
        invitee_contact: str,
        *,
        invitation_id: UUID,
        invitation_revision: int,
    ) -> PreparedFamilyInvitee:
        self.authorize(identity, owner, context, assignment)
        try:
            contact = clean_text(invitee_contact)
            if len(contact) > 256:
                raise ValueError
            if owner.data_origin == "synthetic":
                if not contact.startswith("local_research:"):
                    raise ValueError
                contact = f"local_research:{UUID(contact.removeprefix('local_research:'))}"
            elif contact.startswith("local_research:"):
                raise ValueError
        except ValueError:
            raise ProductError(422, "VALIDATION_FAILED", "请提供与当前资料来源匹配的有效收件身份") from None
        keys = family_keys(self.settings, owner.data_origin)
        binding = FamilyInvitationBinding(
            owner=owner,
            invitation_id=invitation_id,
            invitation_revision=invitation_revision,
            invitee_identity_hash=keys.recipient(
                str(owner.family_id), f"family-contact-v1\0{owner.child_id}\0{contact}"
            ),
            role=assignment.role,
            expires_at=assignment.expires_at,
            policy_version=context.policy.policy_version or "",
            policy_digest=policy_digest(context.policy),
        )
        digest = keys.request(binding.model_dump_json(by_alias=True))
        query = FamilyPrepareQuery(binding=binding, invitee_contact=contact, request_digest=digest)
        value = self.transport.post("families/prepare", query, CanonicalFamilyRecipient, verify=True)
        now = self.clock()
        self.validate_context(identity, owner, context, now)
        if (
            value.binding != binding
            or not hmac.compare_digest(value.request_digest, digest)
            or not value.prepared_at <= now < value.valid_until
            or value.valid_until > assignment.expires_at
            or context.policy.valid_until is None
            or value.valid_until > context.policy.valid_until
            or (value.identity_provider, value.identity_subject) == (owner.identity_provider, owner.identity_subject)
            or (owner.data_origin == "real" and value.identity_provider == "local_research")
            or (
                owner.data_origin == "synthetic"
                and (
                    value.identity_provider != "local_research" or f"local_research:{value.identity_subject}" != contact
                )
            )
        ):
            raise denied()
        receipt = FamilyRecipientReceipt(
            binding=binding,
            request_digest=digest,
            recipient_ref=value.recipient_ref,
            recipient_identity_hash=identity_hash(keys, owner, value.identity_provider, value.identity_subject),
            prepared_at=value.prepared_at,
            valid_until=value.valid_until,
        )
        return PreparedFamilyInvitee(
            binding=receipt.binding,
            request_digest=receipt.request_digest,
            recipient_ref=receipt.recipient_ref,
            recipient_identity_hash=receipt.recipient_identity_hash,
            prepared_at=receipt.prepared_at,
            valid_until=receipt.valid_until,
            receipt_digest=keys.request(receipt.model_dump_json(by_alias=True)),
        )
