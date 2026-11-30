import secrets
import sqlite3
from datetime import datetime, timedelta
from uuid import NAMESPACE_URL, uuid4, uuid5

from shenban.product.children.models import ConsentPurpose, PolicyDocument
from shenban.product.consents.issuance.models import (
    ConsentPolicy,
    ConsentVerificationQuery,
    VerifiedConsentEvidence,
    binding_digest,
    evidence_binding,
)
from shenban.product.database import ProductSettings, connect
from shenban.product.errors import ProductError

PURPOSE_NAMES: dict[ConsentPurpose, str] = {
    "service": "必要服务",
    "recognition_adaptation": "识别适配",
    "voice_synthesis": "本人声线合成",
    "model_improvement": "模型改进",
}


def synthetic_policy(purpose: ConsentPurpose) -> ConsentPolicy:
    name = PURPOSE_NAMES[purpose]
    version = f"synthetic-consent-{purpose}-20261201-v1"
    text = (
        f"本说明仅供指定账号与虚构儿童档案的{name}本机工程测试，不适用于真实儿童或真实声音。"
        "查看不等于同意；其他用途不会随本次选择开启。测试资料不得迁移到正式儿童产品。"
        "正式身份、完整协议、处理地区、保留期限及处置规则需另行审阅。"
        "本人声线仍需独立本人同意及真实安全验证，本机测试许可不证明这些条件成立。"
    )
    return ConsentPolicy(
        available=True,
        purpose=purpose,
        data_origin="synthetic",
        policy_version=version,
        documents=(
            PolicyDocument(document_id=str(uuid5(NAMESPACE_URL, version)), title=f"虚构资料{name}测试说明", text=text),
        ),
        reason="仅限可信入口许可的虚构资料；拒绝可选用途不影响已有必要服务",
    )


class SyntheticConsentPermissions:
    def __init__(self, settings: ProductSettings) -> None:
        self.settings = settings

    def issue(
        self, actor_id: str, query: ConsentVerificationQuery, now: datetime, *, include_speaker_consent: bool
    ) -> VerifiedConsentEvidence:
        evidence = VerifiedConsentEvidence(
            **query.model_dump(),
            verified_at=now,
            valid_until=now + timedelta(minutes=30),
            data_origin="synthetic",
            guardian_confirmed=True,
            speaker_evidence_ref=f"synthetic-speaker-{uuid4()}" if include_speaker_consent else None,
            speaker_child_id=query.child_id if include_speaker_consent else None,
        )
        with connect(self.settings) as connection:
            connection.execute(
                "INSERT INTO synthetic_consent_permissions "
                "(evidence_ref, actor_id, binding_digest, evidence_json, valid_until) VALUES (?, ?, ?, ?, ?)",
                (
                    query.evidence_ref,
                    actor_id,
                    binding_digest(query),
                    evidence.model_dump_json(by_alias=True),
                    evidence.valid_until.timestamp(),
                ),
            )
        return evidence

    def verify(self, actor_id: str, query: ConsentVerificationQuery, now: datetime) -> VerifiedConsentEvidence:
        with connect(self.settings) as connection:
            row = connection.execute(
                "SELECT actor_id, binding_digest, evidence_json, valid_until, used_consent_id "
                "FROM synthetic_consent_permissions WHERE evidence_ref = ?",
                (query.evidence_ref,),
            ).fetchone()
        if (
            row is None
            or row[0] != actor_id
            or not secrets.compare_digest(row[1], binding_digest(query))
            or row[3] <= now.timestamp()
            or row[4] is not None
        ):
            raise ProductError(403, "GRANT_DENIED", "虚构用途许可无效、已使用、已过期或与本次确认不符")
        return VerifiedConsentEvidence.model_validate_json(row[2])

    @staticmethod
    def consume(
        connection: sqlite3.Connection, actor_id: str, evidence: VerifiedConsentEvidence, consent_id: str, now: datetime
    ) -> None:
        result = connection.execute(
            "UPDATE synthetic_consent_permissions SET used_consent_id = ? "
            "WHERE evidence_ref = ? AND actor_id = ? AND binding_digest = ? "
            "AND valid_until > ? AND used_consent_id IS NULL",
            (consent_id, evidence.evidence_ref, actor_id, binding_digest(evidence_binding(evidence)), now.timestamp()),
        )
        if result.rowcount != 1:
            raise ProductError(409, "STATE_TRANSITION_INVALID", "原测试许可已变化，请核对已有同意")
