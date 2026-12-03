from datetime import datetime
from uuid import UUID, uuid4

from pydantic import AwareDatetime, Field, SecretStr, StrictBool, field_serializer

from shenban.product.access import ProductAccess
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.gateway import GatewayTransport
from shenban.product.grants.models import DataOrigin
from shenban.product.grants.ownership import GrantOwner
from shenban.product.identity.models import ActiveSession, Role
from shenban.product.identity.store import secret_digest
from shenban.product.personal_voice.models import PersonalVoice
from shenban.product.report_authority.models import SYNTHETIC_PROVIDER
from shenban.product.scenes.models import Revision


class VoiceVerificationBinding(FrozenModel):
    guardian_id: UUID
    identity_provider: str
    identity_subject: str = Field(repr=False)
    session_id: UUID
    relationship_id: UUID
    relationship_revision: Revision
    child_id: UUID
    voice_id: UUID
    version_id: UUID
    version: Revision
    voice_revision: Revision
    enabled: StrictBool


class _VerificationQuery(FrozenModel):
    binding: VoiceVerificationBinding
    challenge: UUID
    credential: SecretStr = Field(repr=False)

    @field_serializer("credential", when_used="json")
    def serialize_credential(self, credential: SecretStr) -> str:
        return credential.get_secret_value()


class VerifiedVoiceEvidence(FrozenModel):
    binding: VoiceVerificationBinding
    challenge: UUID
    data_origin: DataOrigin
    guardian_confirmed: StrictBool
    verified_at: AwareDatetime
    expires_at: AwareDatetime
    evidence_ref: UUID


def _unavailable() -> ProductError:
    return ProductError(503, "GUARDIAN_GATEWAY_UNAVAILABLE", "受信监护验证服务暂不可用。", retryable=True)


def denied() -> ProductError:
    return ProductError(403, "GUARDIAN_VERIFICATION_DENIED", "声线启停的监护核验未通过或已失效，请重新核验。")


def binding_for(
    access: ProductAccess,
    session: ActiveSession,
    owner: GrantOwner,
    voice: PersonalVoice,
    enabled: bool,
    now: datetime,
) -> VoiceVerificationBinding | None:
    identity = owner.identity
    if owner.data_origin == "synthetic":
        if not access.settings.allow_synthetic_data or identity.identity_provider != SYNTHETIC_PROVIDER:
            raise denied()
        return None
    if now.utcoffset() is None:
        raise ProductError(503, "SERVICE_UNAVAILABLE", "正式声线核验须使用带时区的核对时间。")
    verified_at = identity.verified_at
    if (
        owner.data_origin != "real"
        or identity.status != "active"
        or Role.GUARDIAN not in identity.roles
        or Role.CHILD in identity.roles
        or identity.identity_provider in (SYNTHETIC_PROVIDER, "child_workspace")
        or verified_at is None
        or verified_at.utcoffset() is None
        or verified_at > now
    ):
        raise denied()
    return VoiceVerificationBinding(
        guardian_id=UUID(identity.user_id),
        identity_provider=identity.identity_provider,
        identity_subject=identity.identity_subject,
        session_id=UUID(session.session_id),
        relationship_id=UUID(owner.relationship_id),
        relationship_revision=owner.relationship_revision,
        child_id=voice.child_id,
        voice_id=voice.voice_id,
        version_id=voice.version_id,
        version=voice.version,
        voice_revision=voice.revision,
        enabled=enabled,
    )


def verify(access: ProductAccess, binding: VoiceVerificationBinding, credential: SecretStr) -> VerifiedVoiceEvidence:
    query = _VerificationQuery(binding=binding, challenge=uuid4(), credential=credential)
    evidence = GatewayTransport(
        access.settings.guardian_gateway_url,
        access.settings.guardian_gateway_token,
        failure=_unavailable,
        denied=denied,
    ).post("voices/verify", query, VerifiedVoiceEvidence, verify=True)
    if (
        evidence.data_origin != "real"
        or not evidence.guardian_confirmed
        or evidence.binding != binding
        or evidence.challenge != query.challenge
        or evidence.evidence_ref.int == 0
        or not evidence.verified_at <= access.clock() < evidence.expires_at
    ):
        raise denied()
    return evidence


def proof_digest(reference: UUID, binding: VoiceVerificationBinding | None) -> str:
    if binding is None:
        return secret_digest(str(reference))
    return secret_digest(f"voice/guardian-proof/{reference}/{binding.model_dump_json(by_alias=True)}")
