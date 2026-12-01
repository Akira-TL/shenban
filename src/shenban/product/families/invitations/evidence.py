import hashlib
import hmac
from uuid import UUID

from shenban.product.database import Clock, ProductSettings, utc_now
from shenban.product.errors import ProductError
from shenban.product.families.invitations.models import (
    FamilyAcceptanceBinding,
    FamilyAcceptanceEvidence,
    FamilyAcceptanceQuery,
    FamilyAcceptanceVerification,
    FamilyInvitationAssignment,
    FamilyInvitationBinding,
    PreparedFamilyInvitee,
)
from shenban.product.families.invitations.policy import (
    FamilyInvitationAuthority,
    denied,
    family_keys,
    identity_hash,
    policy_digest,
    receipt_payload,
    validate_identity,
)
from shenban.product.gateway import GatewayTransport
from shenban.product.identity.models import IdentityView


class FamilyInvitationEvidence:
    def __init__(
        self, settings: ProductSettings, clock: Clock = utc_now, *, transport: GatewayTransport | None = None
    ) -> None:
        self.settings, self.clock = settings, clock
        self.authority = FamilyInvitationAuthority(settings, clock, transport=transport)

    def verify(
        self,
        inviter: IdentityView,
        recipient: IdentityView,
        current: FamilyInvitationBinding,
        prepared: PreparedFamilyInvitee,
        identity_proof_ref: str,
    ) -> FamilyAcceptanceEvidence:
        now = self.clock()
        keys = family_keys(self.settings, current.owner.data_origin)
        validate_identity(recipient, current.owner.data_origin, self.settings, now)
        if (
            prepared.binding != current
            or not hmac.compare_digest(prepared.request_digest, keys.request(current.model_dump_json(by_alias=True)))
            or not hmac.compare_digest(
                prepared.receipt_digest, keys.request(receipt_payload(prepared).model_dump_json(by_alias=True))
            )
            or not prepared.prepared_at <= now < prepared.valid_until
            or current.expires_at <= now
            or recipient.user_id == str(current.owner.inviter_id)
            or not hmac.compare_digest(
                prepared.recipient_identity_hash,
                identity_hash(keys, current.owner, recipient.identity_provider, recipient.identity_subject),
            )
        ):
            raise denied()
        context = self.authority.context(inviter, current.owner)
        if current.policy_version != context.policy.policy_version or current.policy_digest != policy_digest(
            context.policy
        ):
            raise ProductError(409, "STATE_TRANSITION_INVALID", "家庭邀请政策已变化，请重新核对或发起邀请")
        self.authority.authorize(
            inviter,
            current.owner,
            context,
            FamilyInvitationAssignment(role=current.role, expires_at=current.expires_at),
        )
        binding = FamilyAcceptanceBinding(
            invitation=current,
            acceptor_id=UUID(recipient.user_id),
            identity_provider=recipient.identity_provider,
            identity_subject=recipient.identity_subject,
            recipient_ref=prepared.recipient_ref,
            recipient_identity_hash=prepared.recipient_identity_hash,
            prepared_receipt_digest=prepared.receipt_digest,
        )
        try:
            query = FamilyAcceptanceQuery(binding=binding, identity_proof_ref=identity_proof_ref)
        except ValueError:
            raise denied() from None
        value = self.authority.transport.post("families/verify", query, FamilyAcceptanceVerification, verify=True)
        now = self.clock()
        self.authority.validate_context(inviter, current.owner, context, now)
        validate_identity(recipient, current.owner.data_origin, self.settings, now)
        if (
            value.binding != binding
            or not hmac.compare_digest(value.identity_proof_ref.encode(), query.identity_proof_ref.encode())
            or value.data_origin != current.owner.data_origin
            or not value.identity_matched
            or not value.relationship_verified
            or not value.verified_at <= now < value.valid_until
            or not prepared.prepared_at <= now < prepared.valid_until
            or value.valid_until > prepared.valid_until
            or value.valid_until > current.expires_at
            or context.policy.valid_until is None
            or value.valid_until > context.policy.valid_until
            or (value.approved_at is not None and value.approved_at > value.verified_at)
            or (context.policy.approved_at is not None and context.policy.approved_at > value.verified_at)
            or (
                current.owner.data_origin == "real"
                and (value.provisional or not value.approval_ref or value.approved_at is None)
            )
        ):
            raise denied()
        return FamilyAcceptanceEvidence(
            binding=binding,
            proof_digest=hashlib.sha256(query.identity_proof_ref.encode()).hexdigest(),
            data_origin=value.data_origin,
            identity_matched=True,
            relationship_verified=True,
            verification_ref=value.verification_ref,
            verified_at=value.verified_at,
            valid_until=value.valid_until,
            provisional=value.provisional,
            approval_ref=value.approval_ref,
            approved_at=value.approved_at,
        )
