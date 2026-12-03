import sqlite3
from datetime import datetime
from uuid import UUID

from shenban.product.child_workspace.access import ActivityAuthority
from shenban.product.collections.plans.models import CollectionPlanVersion
from shenban.product.collections.sample_quality.models import QualityPolicy
from shenban.product.consents.issuance.models import VerifiedConsentEvidence
from shenban.product.deletion_requests.whole_child import require_open
from shenban.product.errors import ProductError
from shenban.product.grants.consents import current_consents
from shenban.product.personal_voice.models import VoiceApproval
from shenban.product.recording_uploads.models import UploadBinding


def no_consent() -> ProductError:
    return ProductError(403, "CONSENT_REVOKED", "需要这位儿童本人及监护人独立确认且仍有效的声线合成用途。")


def active_voice_consent(connection: sqlite3.Connection, scope: ActivityAuthority, now: datetime) -> UUID | None:
    activity = scope.activity
    require_open(connection, activity.child_id)
    consents = current_consents(connection, activity.primary_guardian_id, activity.child_id, activity.data_origin, now)
    entry = next((item for item in consents if item.purpose == "voice_synthesis"), None)
    return UUID(entry.consent_id) if entry is not None else None


def speaker_evidence(connection: sqlite3.Connection, scope: ActivityAuthority, consent_id: UUID, now: datetime) -> str:
    if active_voice_consent(connection, scope, now) != consent_id:
        raise no_consent()
    row = connection.execute(
        "SELECT evidence_json,created_at FROM product_consent_evidence WHERE consent_id=?",
        (str(consent_id),),
    ).fetchone()
    if row is None:
        raise no_consent()
    evidence = VerifiedConsentEvidence.model_validate_json(row[0])
    if (
        evidence.child_id != scope.activity.child_id
        or evidence.relationship_id != scope.relationship_id
        or evidence.relationship_revision != scope.relationship_revision
        or evidence.data_origin != scope.activity.data_origin
        or evidence.purpose != "voice_synthesis"
        or evidence.speaker_child_id != evidence.child_id
        or not evidence.guardian_confirmed
        or not evidence.speaker_evidence_ref
        or evidence.speaker_evidence_ref == evidence.evidence_ref
        or not evidence.verified_at.timestamp() <= row[1] < evidence.valid_until.timestamp()
    ):
        raise no_consent()
    return evidence.speaker_evidence_ref


def binding_matches(original: UploadBinding, current: UploadBinding) -> bool:
    return (
        original.purpose == "voice_synthesis"
        and original.model_copy(
            update={
                "actor_id": current.actor_id,
                "session_id": current.session_id,
                "provider": current.provider,
                "subject": current.subject,
            }
        )
        == current
    )


def require_plan_policy(plan: CollectionPlanVersion, policy: QualityPolicy, approval: VoiceApproval) -> None:
    if (
        (plan.collection_plan_version_id, plan.data_origin) != (approval.plan_version_id, approval.data_origin)
        or policy.sample_rate != approval.sample_rate
        or approval.minimum_samples > len(plan.items)
    ):
        raise ProductError(503, "VOICE_POLICY_UNAVAILABLE", "采集计划、录音质量规则与获准声线服务的规格不一致。")
