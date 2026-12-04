import sqlite3
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from math import fsum
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import TypeAdapter

from shenban.product.analysis.approvals import ApprovedItem, ApprovedVersion, active_versions
from shenban.product.analysis.errors import ErrorStatistics, summarize_errors
from shenban.product.analysis.models import AnalysisVersion, MetricReason, MissingReason, PhonemeMetric, PracticeScore
from shenban.product.child_workspace.access import ActivityAuthority
from shenban.product.children.age import age_in_timezone
from shenban.product.contents.catalog import ContentCatalog
from shenban.product.contents.models import PracticeItem
from shenban.product.contents.package import Snapshot
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.overview.models import MetricPeriod
from shenban.product.pronunciation.models import Evaluation, InputRef
from shenban.product.pronunciation.service import validate
from shenban.product.recording_uploads.models import PracticeRecordingRef, ReserveUpload

CONSENTS = TypeAdapter(tuple[str, ...])

SCORES = """
SELECT e.operation_id,e.policy_version_id,e.receipt_json,e.recorded_at,a.attempt_id,a.item_id,a.created_at,
       s.training_session_id,s.content_version_id,s.child_id,r.recording_id,r.revision,r.sha256,r.duration_ms,
       r.consent_ids_json,u.request_json
FROM product_training_sessions s
JOIN product_training_attempts a ON a.training_session_id=s.training_session_id
JOIN product_pronunciation_evaluations e ON e.attempt_id=a.attempt_id AND e.recording_id=a.recording_id
JOIN product_recordings r ON r.recording_id=a.recording_id AND r.child_id=s.child_id AND r.actor_id=s.actor_id
JOIN recording_processing_jobs j ON j.recording_id=r.recording_id AND j.status='succeeded'
JOIN recording_uploads u ON u.upload_id=j.upload_id AND u.child_id=s.child_id AND u.actor_id=r.actor_id
LEFT JOIN recording_test_capture_permits p ON p.permit_id=u.permit_id
WHERE s.child_id=? AND s.status<>'cancelled' AND a.status IN ('valid','unscored') AND e.outcome='scored'
  AND r.data_origin='real' AND r.fixture_provenance IS NULL AND r.purpose='service' AND r.status='ready'
  AND r.retention_until>? AND u.state='ready'
  AND (u.permit_id IS NULL OR (p.permit_id IS NOT NULL AND p.revoked_at IS NULL))
  AND NOT EXISTS (SELECT 1 FROM product_data_deletion_recordings d WHERE d.recording_id=r.recording_id)
  AND a.created_at>=? AND a.created_at<? AND a.created_at<=?
"""


@dataclass(frozen=True)
class ScoredRecording:
    evidence: Evaluation
    approval: ApprovedItem
    value: float


@dataclass(frozen=True)
class Scores:
    versions: tuple[AnalysisVersion, ...] = ()
    selected: AnalysisVersion | None = None
    overall: PracticeScore | None = None
    phonemes: tuple[PhonemeMetric, ...] = ()
    scored_attempts: frozenset[UUID] = frozenset()
    reason: MissingReason | None = "ASSESSMENT_UNAVAILABLE"
    error_statistics: ErrorStatistics = ErrorStatistics()


def fitted(
    row: sqlite3.Row,
    evidence: Evaluation,
    item: ApprovedItem,
    consent_id: str,
    now: datetime,
) -> ScoredRecording | None:
    policy = item.policy
    source = InputRef(
        training_session_id=row["training_session_id"],
        attempt_id=row["attempt_id"],
        content_version_id=row["content_version_id"],
        item_id=row["item_id"],
        recording_id=row["recording_id"],
        recording_revision=row["revision"],
        recording_sha256=row["sha256"],
        duration_ms=row["duration_ms"],
        kind=item.material.kind,
    )
    reference = PracticeRecordingRef(
        training_session_id=source.training_session_id,
        item_id=source.item_id,
        attempt_id=source.attempt_id,
    )
    upload = ReserveUpload.model_validate_json(row["request_json"])
    if (
        evidence.status != "scored"
        or evidence.score is None
        or evidence.request.source != source
        or str(evidence.request.operation_id) != row["operation_id"]
        or str(evidence.request.policy_version_id) != row["policy_version_id"]
        or evidence.request.policy_version_id != policy.policy_version_id
        or evidence.request.model_version_id != policy.model_version_id
        or not policy.verified_at <= now < policy.valid_until
        or not row["created_at"] <= evidence.observed_at.timestamp() <= row["recorded_at"] <= now.timestamp()
        or set(CONSENTS.validate_json(row["consent_ids_json"])) != {consent_id}
        or upload.practice != reference
        or upload.purpose != "service"
        or str(upload.consent_id) != consent_id
        or str(upload.child_id) != row["child_id"]
    ):
        return None
    validate(evidence, evidence.request, policy, now)
    return ScoredRecording(evidence, item, evidence.score)


def current_material(
    conn: sqlite3.Connection,
    catalog: ContentCatalog,
    session: ActiveSession,
    version_id: UUID,
) -> Snapshot | None:
    try:
        row = catalog.published(conn, session, version_id)
    except ProductError as error:
        if error.status in (404, 410):
            return None
        raise
    material = Snapshot.model_validate_json(row["snapshot"])
    return material if material.data_origin == "real" and material.version_id == version_id else None


def compatible_recordings(
    conn: sqlite3.Connection,
    catalog: ContentCatalog,
    session: ActiveSession,
    authority: ActivityAuthority,
    period: MetricPeriod,
    now: datetime,
    versions: tuple[ApprovedVersion, ...],
) -> dict[UUID, list[ScoredRecording]]:
    zone = ZoneInfo(period.timezone)
    last_day = min(period.end, now.astimezone(zone).date())
    if last_day < period.start:
        return {}
    first = datetime.combine(period.start, time.min, zone).timestamp()
    until = datetime.combine(last_day + timedelta(days=1), time.min, zone).timestamp()
    child_id = authority.activity.child_id
    profile = conn.execute("SELECT birth_date,age_years FROM product_children WHERE child_id=?", (child_id,)).fetchone()
    if profile is None:
        return {}
    birth = date.fromisoformat(profile[0]) if profile[0] is not None else None
    current_age = age_in_timezone(birth, now, period.timezone) if birth is not None else profile[1]
    if type(current_age) is not int:
        return {}

    approvals = {item.identity(): (version.analysis_version, item) for version in versions for item in version.items}
    materials: dict[UUID, Snapshot | None] = {}
    accepted: list[tuple[UUID, ScoredRecording]] = []
    for row in conn.execute(SCORES, (child_id, now.timestamp(), first, until, now.timestamp())):
        try:
            evidence = Evaluation.model_validate_json(row["receipt_json"])
            request = evidence.request
            recorded = request.source
            match = approvals.get(
                (recorded.content_version_id, recorded.item_id, request.model_version_id, request.policy_version_id),
            )
            if match is None:
                continue
            version, approval = match
            result = fitted(row, evidence, approval, authority.consent_id, now)
            if result is None:
                continue
            policy = approval.policy
            submitted = datetime.fromtimestamp(row["created_at"], UTC)
            age = age_in_timezone(birth, submitted, period.timezone) if birth is not None else current_age
            if not (
                policy.min_age_years <= age <= policy.max_age_years
                and policy.min_age_years <= current_age <= policy.max_age_years
            ):
                continue
            identifier = recorded.content_version_id
            if identifier not in materials:
                materials[identifier] = current_material(conn, catalog, session, identifier)
            material = materials[identifier]
            if material is None or not (
                material.age_range.min_years <= age <= material.age_range.max_years
                and material.age_range.min_years <= current_age <= material.age_range.max_years
            ):
                continue
            if not any(
                isinstance(item, PracticeItem) and item.item_id == recorded.item_id and item.kind == recorded.kind
                for item in material.items
            ):
                continue
            accepted.append((version, result))
        except (ValueError, OverflowError):
            continue
        except ProductError as error:
            if error.status != 503:
                raise
    occurrences = Counter(item.evidence.evaluation_id for _, item in accepted)
    grouped: dict[UUID, list[ScoredRecording]] = {}
    for version, item in accepted:
        if occurrences[item.evidence.evaluation_id] == 1:
            grouped.setdefault(version, []).append(item)
    return grouped


def details(version: ApprovedVersion, rows: list[ScoredRecording]) -> AnalysisVersion:
    policy = version.items[0].policy
    return AnalysisVersion(
        analysis_version=version.analysis_version,
        model_label=policy.model_label,
        algorithm_version=policy.model_version_id,
        policy_version_id=policy.policy_version_id,
        validation_report_id=policy.validation_report_id,
        professional_approval_id=policy.professional_approval_id,
        analysis_approval_id=version.approval_id,
        sample_count=len(rows),
        latest_evaluated_at=max(item.evidence.observed_at for item in rows),
    )


def phonemes(version: ApprovedVersion, rows: list[ScoredRecording]) -> tuple[PhonemeMetric, ...]:
    configured = sorted({target.phoneme for item in version.items for target in item.phoneme_targets})
    sample_count: Counter[str] = Counter()
    needs_practice: Counter[str] = Counter()
    for row in rows:
        targets = {item.target_id: item.phoneme for item in row.approval.phoneme_targets}
        seen: set[str] = set()
        marked: set[str] = set()
        for part in row.evidence.segments:
            sound = targets.get(part.target_id)
            if sound is not None:
                seen.add(sound)
                if part.result == "needs_practice":
                    marked.add(sound)
        sample_count.update(seen)
        needs_practice.update(marked)
    return tuple(
        PhonemeMetric(
            phoneme=sound,
            sample_count=sample_count[sound],
            minimum_samples=version.minimum_phoneme_samples,
            value=needs_practice[sound] / sample_count[sound]
            if sample_count[sound] >= version.minimum_phoneme_samples
            else None,
            needs_practice_count=needs_practice[sound]
            if sample_count[sound] >= version.minimum_phoneme_samples
            else None,
            reason="NO_RESULTS"
            if sample_count[sound] == 0
            else "INSUFFICIENT_SAMPLES"
            if sample_count[sound] < version.minimum_phoneme_samples
            else None,
        )
        for sound in configured
    )


def read_scores(
    conn: sqlite3.Connection,
    catalog: ContentCatalog,
    session: ActiveSession,
    authority: ActivityAuthority,
    period: MetricPeriod,
    now: datetime,
    requested: str | None,
) -> Scores:
    versions = active_versions(now) if authority.activity.data_origin == "real" else ()
    table = conn.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='product_pronunciation_evaluations'",
    ).fetchone()
    groups = (
        compatible_recordings(conn, catalog, session, authority, period, now, versions) if versions and table else {}
    )
    eligible = tuple(
        details(version, groups[version.analysis_version]) for version in versions if version.analysis_version in groups
    )
    assessed = frozenset(item.evidence.request.source.attempt_id for rows in groups.values() for item in rows)
    if requested is not None:
        selected = next((item for item in eligible if str(item.analysis_version) == requested.lower()), None)
        if selected is None:
            raise ProductError(404, "ANALYSIS_VERSION_UNAVAILABLE", "当前范围没有可读取的发音分析版本")
    elif len(eligible) == 1:
        selected = eligible[0]
    elif eligible:
        return Scores(versions=eligible, scored_attempts=assessed, reason="INCOMPARABLE_VERSIONS")
    else:
        return Scores(reason="NO_RESULTS" if versions and table else "ASSESSMENT_UNAVAILABLE")
    version = next(item for item in versions if item.analysis_version == selected.analysis_version)
    rows = groups[selected.analysis_version]
    count = len(rows)
    policy = version.items[0].policy
    result = fsum(item.value / count for item in rows) if count >= version.minimum_samples else None
    reason: MetricReason | None = "INSUFFICIENT_SAMPLES" if result is None else None
    overall = PracticeScore(
        value=max(policy.scale_min, min(policy.scale_max, result)) if result is not None else None,
        scale_label=policy.scale_label,
        scale_min=policy.scale_min,
        scale_max=policy.scale_max,
        minimum_samples=version.minimum_samples,
        reason=reason,
    )
    return Scores(
        versions=eligible,
        selected=selected,
        overall=overall,
        phonemes=phonemes(version, rows),
        scored_attempts=assessed,
        reason=reason,
        error_statistics=summarize_errors(version, (item.evidence for item in rows)),
    )
