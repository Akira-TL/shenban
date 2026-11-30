from shenban.product.avatars.models import UploadTarget
from shenban.product.avatars.storage.cleanup import TEMPORARY_TTL
from shenban.product.avatars.storage.permissions import actor_allowed, child_authority, prepared
from shenban.product.children.onboarding.policy import OnboardingAuthority, context_digest
from shenban.product.database import Clock, ProductSettings, connect, utc_now
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession


class AvatarAuthorization:
    def __init__(self, settings: ProductSettings, clock: Clock = utc_now) -> None:
        self.settings = settings
        self.clock = clock
        self.authority = OnboardingAuthority(settings, clock)

    def onboarding(self, session: ActiveSession, consent_id: str) -> UploadTarget:
        now = self.clock()
        identity = session.identity
        with connect(self.settings) as connection:
            actor_allowed(connection, identity.user_id)
            value = prepared(connection, self.settings, identity.user_id, consent_id, now)
        context = self.authority.context(identity)
        if not context.available or not context.photo_staging_allowed:
            raise ProductError(403, "GRANT_DENIED", "当前有效协议未允许首次建档照片暂存，可选择虚拟头像")
        if (
            context.policy_version != value.policy_version
            or context.data_origin != value.data_origin
            or context_digest(context) != value.policy_digest
        ):
            raise ProductError(409, "CONFLICT", "头像相关协议或资料来源已变化，请重新核验并准备")
        evidence = self.authority.verify(identity, value.verification_ref, value.profile_digest, value.policy_version)
        now = self.clock()
        if (
            evidence.verification_ref != value.verification_ref
            or evidence.identity_provider != identity.identity_provider
            or evidence.identity_subject != identity.identity_subject
            or evidence.profile_digest != value.profile_digest
            or evidence.policy_version != value.policy_version
            or evidence.data_origin != value.data_origin
            or not evidence.evidence_ref.strip()
            or evidence.verified_at > now
            or evidence.expires_at <= now
            or value.expires_at <= now
            or (identity.identity_provider == "local_research" and value.data_origin != "synthetic")
        ):
            raise ProductError(403, "GRANT_DENIED", "头像提交核验与当前账号或资料不符")
        return UploadTarget(
            scope_child_id=None,
            onboarding_consent_id=consent_id,
            data_origin=value.data_origin,
            expires_at=min(now + TEMPORARY_TTL, value.expires_at, evidence.expires_at),
            preparation=value,
        )

    def child(self, session: ActiveSession, child_id: str) -> UploadTarget:
        now = self.clock()
        with connect(self.settings) as connection:
            value = child_authority(connection, self.settings, session.identity.user_id, child_id, now)
        return UploadTarget(
            scope_child_id=child_id,
            onboarding_consent_id=None,
            data_origin=value.data_origin,
            expires_at=now + TEMPORARY_TTL,
        )
