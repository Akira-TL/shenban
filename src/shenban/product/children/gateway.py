from typing import Literal

from shenban.product.children.models import (
    ConsentPurpose,
    OnboardingContext,
    ProfileRules,
    VerificationQuery,
    VerifiedEvidence,
)
from shenban.product.consents.issuance.models import (
    ConsentPolicy,
    ConsentPolicyQuery,
    ConsentVerificationQuery,
    VerifiedConsentEvidence,
    evidence_binding,
)
from shenban.product.database import Clock, ProductSettings, utc_now
from shenban.product.errors import ApiModel, ProductError
from shenban.product.gateway import GatewayTransport
from shenban.product.identity.models import IdentityView


class _ContextQuery(ApiModel):
    identity_provider: str
    identity_subject: str


class GuardianGateway:
    def __init__(self, settings: ProductSettings, clock: Clock = utc_now) -> None:
        self._settings = settings
        self._clock = clock

    def context(self, identity: IdentityView) -> OnboardingContext:
        if not self._settings.guardian_gateway_url or not self._settings.guardian_gateway_token:
            return self._unavailable("尚未配置受信监护验证服务及服务凭据，不能接入真实儿童资料")
        context = self._post(
            "context",
            _ContextQuery(identity_provider=identity.identity_provider, identity_subject=identity.identity_subject),
            OnboardingContext,
        )
        if context.data_origin != "real":
            return self._unavailable("监护验证服务未提供真实来源的协议与规则，暂不能接入真实儿童资料")
        if not context.available:
            return self._unavailable("受信监护验证服务当前未开放建档，请稍后重试或联系服务负责人")
        if not context.approval_ref or not context.approval_ref.strip() or context.approved_at is None:
            return self._unavailable("监护验证服务缺少协议与规则的批准引用或批准时间，暂不能接入真实儿童资料")
        if context.rules.provisional:
            return self._unavailable("监护验证服务提供的档案规则仍为暂定版本，暂不能接入真实儿童资料")
        if not context.policy_version or not context.policy_version.strip() or not context.documents:
            return self._unavailable("监护验证服务未提供完整协议正文及协议版本，暂不能接入真实儿童资料")
        if any(
            not document.document_id.strip() or not document.title.strip() or not document.text.strip()
            for document in context.documents
        ):
            return self._unavailable("监护验证服务提供的协议内容不完整，暂不能接入真实儿童资料")
        return context

    def verify(self, query: VerificationQuery) -> VerifiedEvidence:
        evidence = self._post("verify", query, VerifiedEvidence)
        now = self._clock()
        if (
            evidence.data_origin != "real"
            or evidence.identity_provider != query.identity_provider
            or evidence.identity_subject != query.identity_subject
            or evidence.verification_ref != query.verification_ref
            or evidence.profile_digest != query.profile_digest
            or evidence.policy_version != query.policy_version
            or not evidence.evidence_ref.strip()
            or not evidence.verified_at <= now < evidence.expires_at
        ):
            raise self._denied()
        return evidence

    def _post[Model: ApiModel](
        self,
        operation: Literal["context", "verify", "consents/context", "consents/verify"],
        query: ApiModel,
        model: type[Model],
    ) -> Model:
        return GatewayTransport(
            self._settings.guardian_gateway_url,
            self._settings.guardian_gateway_token,
            failure=self._failure,
            denied=self._denied,
        ).post(operation, query, model, verify=operation in ("verify", "consents/verify"))

    @staticmethod
    def _unavailable(reason: str) -> OnboardingContext:
        return OnboardingContext(
            available=False,
            data_origin="real",
            rules=ProfileRules(),
            documents=(),
            policy_version=None,
            reason=reason,
        )

    @staticmethod
    def _failure() -> ProductError:
        return ProductError(
            503,
            "GUARDIAN_GATEWAY_UNAVAILABLE",
            "受信监护验证服务暂不可用，请稍后重试或联系服务负责人",
            retryable=True,
        )

    @staticmethod
    def _denied() -> ProductError:
        return ProductError(403, "GUARDIAN_VERIFICATION_DENIED", "监护验证未通过或已失效，请重新完成验证")

    def consent_context(self, identity: IdentityView, child_id: str, purpose: ConsentPurpose) -> ConsentPolicy:
        return self._post(
            "consents/context",
            ConsentPolicyQuery(
                identity_provider=identity.identity_provider,
                identity_subject=identity.identity_subject,
                child_id=child_id,
                purpose=purpose,
            ),
            ConsentPolicy,
        )

    def verify_consent(self, query: ConsentVerificationQuery) -> VerifiedConsentEvidence:
        evidence = self._post("consents/verify", query, VerifiedConsentEvidence)
        if (
            evidence_binding(evidence) != query
            or evidence.data_origin != "real"
            or not evidence.guardian_confirmed
            or not evidence.verified_at <= self._clock() < evidence.valid_until
        ):
            raise self._denied()
        return evidence
