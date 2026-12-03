from uuid import UUID, uuid4

from pydantic import AwareDatetime, Field, SecretStr, StrictBool, StrictInt, field_serializer

from shenban.product.access import ProductAccess
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.gateway import GatewayTransport
from shenban.product.grants.models import DataOrigin


class DeletionVerificationBinding(FrozenModel):
    guardian_id: UUID
    child_id: UUID
    identity_provider: str
    identity_subject: str = Field(repr=False)
    session_id: UUID
    relationship_id: UUID
    relationship_revision: StrictInt
    scope_digest: str
    approval_ref: UUID
    policy_revision: StrictInt


class _DeletionVerificationQuery(FrozenModel):
    binding: DeletionVerificationBinding
    challenge: UUID
    credential: SecretStr = Field(repr=False)

    @field_serializer("credential", when_used="json")
    def serialize_credential(self, credential: SecretStr) -> str:
        return credential.get_secret_value()


class VerifiedDeletionEvidence(FrozenModel):
    binding: DeletionVerificationBinding
    challenge: UUID
    data_origin: DataOrigin
    guardian_confirmed: StrictBool
    verified_at: AwareDatetime
    expires_at: AwareDatetime
    evidence_ref: UUID


def _unavailable() -> ProductError:
    return ProductError(503, "GUARDIAN_GATEWAY_UNAVAILABLE", "受信监护验证服务暂不可用", retryable=True)


def _denied() -> ProductError:
    return ProductError(403, "GUARDIAN_VERIFICATION_DENIED", "删除申请的监护二次验证未通过或已失效")


def verify_formal_deletion(
    access: ProductAccess, binding: DeletionVerificationBinding, credential: str
) -> VerifiedDeletionEvidence:
    if not credential.strip():
        raise _denied()
    query = _DeletionVerificationQuery(binding=binding, challenge=uuid4(), credential=SecretStr(credential))
    evidence = GatewayTransport(
        access.settings.guardian_gateway_url,
        access.settings.guardian_gateway_token,
        failure=_unavailable,
        denied=_denied,
    ).post("deletions/verify", query, VerifiedDeletionEvidence, verify=True)
    if (
        evidence.data_origin != "real"
        or not evidence.guardian_confirmed
        or evidence.binding != binding
        or evidence.challenge != query.challenge
        or evidence.evidence_ref.int == 0
        or not evidence.verified_at <= access.clock() < evidence.expires_at
    ):
        raise _denied()
    return evidence
