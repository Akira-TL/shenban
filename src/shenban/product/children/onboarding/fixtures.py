from datetime import UTC, datetime, timedelta
from uuid import NAMESPACE_URL, uuid4, uuid5

from shenban.product.children.models import (
    ChildProfile,
    OnboardingContext,
    PolicyDocument,
    ProfileRules,
    VerifiedEvidence,
    profile_digest,
)
from shenban.product.children.onboarding.validation import validate_profile
from shenban.product.database import Clock, ProductSettings, connect, utc_now
from shenban.product.errors import ProductError
from shenban.product.identity.models import IdentityView, Role
from shenban.product.identity.store import IdentityStore

POLICY_VERSION = "synthetic-onboarding-20261130-v1"
SCHEMA = """
CREATE TABLE IF NOT EXISTS synthetic_child_permissions (
    verification_ref TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES identity_users(user_id),
    profile_digest TEXT NOT NULL,
    issued_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    used_child_id TEXT
);
"""


def synthetic_context() -> OnboardingContext:
    texts = (
        (
            "terms",
            "虚构资料使用说明",
            "本说明只适用于虚构资料的本机工程测试，不适用于真实儿童。必要同意仅用于建立测试档案、关联和基础表达；不提交不会创建儿童档案。个人声线和识别适配须另行满足用途及能力条件。",
        ),
        (
            "privacy",
            "本机测试资料保护说明",
            "不得输入真实儿童资料或上传未获准的原音和照片。测试资料保存在本机受控数据库，不作为正式产品资料迁移；正式身份渠道、处理地区、保留及删除期限仍待审核。当前文本不构成正式隐私政策。",
        ),
        (
            "purposes",
            "测试资料用途与选择",
            "本说明不适用于真实儿童。模型改进用途默认关闭，拒绝不影响基础文字和短语表达；声线合成与识别适配不会由该选择自动授权。查看说明不等于同意，提交失败不能显示完成，结果未知须核对实际状态。",
        ),
    )
    return OnboardingContext(
        available=True,
        data_origin="synthetic",
        rules=ProfileRules(allow_last_archive=True),
        documents=tuple(
            PolicyDocument(document_id=str(uuid5(NAMESPACE_URL, f"{POLICY_VERSION}/{key}")), title=title, text=text)
            for key, title, text in texts
        ),
        policy_version=POLICY_VERSION,
        reason="仅限受控许可对应的虚构资料，不允许接入真实儿童",
        photo_staging_allowed=True,
    )


class SyntheticPermissions:
    def __init__(self, settings: ProductSettings) -> None:
        self.settings = settings
        with connect(settings) as connection:
            connection.executescript(SCHEMA)

    def verify(
        self, identity: IdentityView, reference: str, digest: str, version: str, now: datetime
    ) -> VerifiedEvidence:
        with connect(self.settings) as connection:
            row = connection.execute(
                "SELECT user_id, profile_digest, issued_at, expires_at, used_child_id "
                "FROM synthetic_child_permissions WHERE verification_ref = ?",
                (reference,),
            ).fetchone()
        if (
            row is None
            or row[0] != identity.user_id
            or row[1] != digest
            or row[3] <= now.timestamp()
            or row[4] is not None
            or version != POLICY_VERSION
        ):
            raise ProductError(403, "GRANT_DENIED", "虚构资料许可无效、已使用、已过期或与当前资料不符")
        return VerifiedEvidence(
            verification_ref=reference,
            identity_provider=identity.identity_provider,
            identity_subject=identity.identity_subject,
            profile_digest=digest,
            policy_version=version,
            verified_at=datetime.fromtimestamp(row[2], UTC),
            expires_at=datetime.fromtimestamp(row[3], UTC),
            evidence_ref=reference,
            data_origin="synthetic",
        )


def issue_synthetic_permission(
    settings: ProductSettings, user_id: str, profile: ChildProfile, *, clock: Clock = utc_now
) -> VerifiedEvidence:
    if not settings.allow_synthetic_data:
        raise ValueError("未明确启用合成资料测试模式")
    identities = IdentityStore(settings)
    permissions = SyntheticPermissions(settings)
    now = clock()
    validate_profile(profile, ProfileRules(), now)
    with connect(settings) as connection:
        identity = identities.identity(connection, user_id, now=now)
        if identity.identity_provider != "local_research" or Role.GUARDIAN not in identity.roles:
            raise ValueError("合成资料许可只供受控本机监护测试账号")
        reference = str(uuid4())
        connection.execute(
            "INSERT INTO synthetic_child_permissions VALUES (?, ?, ?, ?, ?, NULL)",
            (reference, user_id, profile_digest(profile), now.timestamp(), (now + timedelta(minutes=30)).timestamp()),
        )
    return permissions.verify(identity, reference, profile_digest(profile), POLICY_VERSION, now)
