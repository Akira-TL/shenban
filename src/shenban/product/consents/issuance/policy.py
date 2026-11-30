from typing import Literal

from shenban.product.children.gateway import GuardianGateway
from shenban.product.children.models import ConsentPurpose
from shenban.product.consents.issuance.models import (
    ConsentPolicy,
    ConsentSubject,
    ConsentVerificationQuery,
    VerifiedConsentEvidence,
    evidence_binding,
)
from shenban.product.consents.issuance.synthetic import SyntheticConsentPermissions, synthetic_policy
from shenban.product.database import Clock, ProductSettings, utc_now
from shenban.product.errors import ProductError
from shenban.product.identity.models import IdentityView


class ConsentAuthority:
    def __init__(self, settings: ProductSettings, clock: Clock = utc_now) -> None:
        self.settings = settings
        self.clock = clock
        self.synthetic = SyntheticConsentPermissions(settings)

    def context(self, identity: IdentityView, subject: ConsentSubject, purpose: ConsentPurpose) -> ConsentPolicy:
        if (
            self.settings.allow_synthetic_data
            and identity.identity_provider == "local_research"
            and subject.data_origin == "synthetic"
        ):
            return synthetic_policy(purpose)
        if identity.identity_provider == "local_research" or identity.verified_at is None:
            return self.unavailable(subject, purpose, "当前身份未完成这项正式用途所需的核验")
        if subject.data_origin != "real":
            return self.unavailable(subject, purpose, "当前身份不能为这类资料增加用途")
        if not self.settings.guardian_gateway_url or not self.settings.guardian_gateway_token:
            return self.unavailable(subject, purpose, "当前尚不能完成这项授权，请联系服务负责人")
        policy = GuardianGateway(self.settings, self.clock).consent_context(identity, subject.child_id, purpose)
        if (
            not policy.available
            or policy.purpose != purpose
            or policy.data_origin != "real"
            or policy.provisional
            or not policy.policy_version
            or not policy.policy_version.strip()
            or not policy.approval_ref
            or not policy.approval_ref.strip()
            or policy.approved_at is None
            or policy.approved_at > self.clock()
            or not policy.documents
            or any(
                not item.document_id.strip() or not item.title.strip() or not item.text.strip()
                for item in policy.documents
            )
        ):
            return self.unavailable(subject, purpose, "当前未提供这项用途的有效版本和完整说明")
        return policy

    def verify(
        self, identity: IdentityView, query: ConsentVerificationQuery, origin: Literal["synthetic", "real"]
    ) -> VerifiedConsentEvidence:
        if (
            self.settings.allow_synthetic_data
            and identity.identity_provider == "local_research"
            and origin == "synthetic"
        ):
            evidence = self.synthetic.verify(identity.user_id, query, self.clock())
        else:
            if origin != "real" or identity.identity_provider == "local_research" or identity.verified_at is None:
                raise ProductError(403, "GRANT_DENIED", "当前身份不能增加这项资料用途")
            evidence = GuardianGateway(self.settings, self.clock).verify_consent(query)
        if (
            evidence_binding(evidence) != query
            or evidence.data_origin != origin
            or not evidence.guardian_confirmed
            or not evidence.verified_at <= self.clock() < evidence.valid_until
        ):
            raise ProductError(403, "GRANT_DENIED", "用途确认未通过、已过期或与当前资料不符")
        if query.purpose == "voice_synthesis" and (
            not evidence.speaker_evidence_ref
            or not evidence.speaker_evidence_ref.strip()
            or evidence.speaker_evidence_ref == evidence.evidence_ref
            or evidence.speaker_child_id != query.child_id
        ):
            raise ProductError(403, "GRANT_DENIED", "本人声线用途还需要这位儿童本人的独立同意证据")
        return evidence

    @staticmethod
    def unavailable(subject: ConsentSubject, purpose: ConsentPurpose, reason: str) -> ConsentPolicy:
        return ConsentPolicy(available=False, purpose=purpose, data_origin=subject.data_origin, reason=reason)
