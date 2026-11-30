import hashlib

from shenban.product.children.models import OnboardingContext, ProfileRules, VerificationQuery, VerifiedEvidence
from shenban.product.children.onboarding.fixtures import SyntheticPermissions, synthetic_context
from shenban.product.database import Clock, ProductSettings, utc_now
from shenban.product.errors import ProductError
from shenban.product.identity.models import IdentityView


def context_digest(context: OnboardingContext) -> str:
    content = context.model_dump_json(
        include={
            "data_origin",
            "rules",
            "documents",
            "policy_version",
            "approval_ref",
            "approved_at",
            "photo_staging_allowed",
        },
        by_alias=True,
    )
    return hashlib.sha256(content.encode()).hexdigest()


class OnboardingAuthority:
    def __init__(self, settings: ProductSettings, clock: Clock = utc_now) -> None:
        self.settings = settings
        self.clock = clock
        self.synthetic = SyntheticPermissions(settings)

    def context(self, identity: IdentityView) -> OnboardingContext:
        if self.settings.allow_synthetic_data and identity.identity_provider == "local_research":
            return synthetic_context()
        if identity.identity_provider == "local_research" or identity.verified_at is None:
            return OnboardingContext(
                available=False,
                data_origin="real",
                rules=ProfileRules(),
                reason="当前身份未完成正式核验，不能接入真实儿童资料",
            )
        from shenban.product.children.gateway import GuardianGateway

        return GuardianGateway(self.settings, self.clock).context(identity)

    def verify(self, identity: IdentityView, reference: str, digest: str, version: str) -> VerifiedEvidence:
        if self.settings.allow_synthetic_data and identity.identity_provider == "local_research":
            return self.synthetic.verify(identity, reference, digest, version, self.clock())
        if identity.identity_provider == "local_research" or identity.verified_at is None:
            raise ProductError(403, "GRANT_DENIED", "需要有效的正式监护身份核验")
        from shenban.product.children.gateway import GuardianGateway

        evidence = GuardianGateway(self.settings, self.clock).verify(
            VerificationQuery(
                identity_provider=identity.identity_provider,
                identity_subject=identity.identity_subject,
                verification_ref=reference,
                profile_digest=digest,
                policy_version=version,
            )
        )
        if evidence.expires_at <= self.clock() or evidence.verified_at > self.clock():
            raise ProductError(403, "GRANT_DENIED", "监护核验结果已过期或时间无效")
        return evidence
