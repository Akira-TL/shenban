import sqlite3
from datetime import datetime
from os import environ
from uuid import UUID

from shenban.product.access import ProductAccess
from shenban.product.contents.catalog import ContentCatalog
from shenban.product.contents.storage import validate_media
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.gateway import GatewayTransport
from shenban.product.identity.models import ActiveSession
from shenban.product.pronunciation.models import (
    Advice,
    Evaluation,
    EvaluationRequest,
    Feedback,
    MaterialRef,
    Policy,
    PolicyReceipt,
    Reason,
    ScoredFeedback,
)
from shenban.product.pronunciation.source import PracticeSource, Source, denied, unavailable
from shenban.product.recordings.access import RecordingMediaAccess
from shenban.product.training_practice.store import transaction

SCHEMA = """
CREATE TABLE IF NOT EXISTS product_pronunciation_evaluations (
    operation_id TEXT PRIMARY KEY,
    attempt_id TEXT NOT NULL REFERENCES product_training_attempts(attempt_id) ON DELETE CASCADE,
    recording_id TEXT NOT NULL REFERENCES product_recordings(recording_id) ON DELETE CASCADE,
    policy_version_id TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK(outcome IN ('scored','unscored')),
    receipt_json TEXT NOT NULL,
    recorded_at REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS product_pronunciation_score_policy
    ON product_pronunciation_evaluations(attempt_id,policy_version_id) WHERE outcome='scored';
CREATE INDEX IF NOT EXISTS product_pronunciation_recording ON product_pronunciation_evaluations(recording_id);
CREATE TRIGGER IF NOT EXISTS product_pronunciation_erased_recording
    AFTER INSERT ON product_data_deletion_recordings BEGIN
    DELETE FROM product_pronunciation_evaluations WHERE recording_id=NEW.recording_id;
END;
CREATE TRIGGER IF NOT EXISTS product_pronunciation_deleted_recording
    AFTER UPDATE OF status ON product_recordings WHEN NEW.status='deleted' BEGIN
    DELETE FROM product_pronunciation_evaluations WHERE recording_id=NEW.recording_id;
END;
"""


def gateway() -> GatewayTransport | None:
    url = environ.get("SHENBAN_PRONUNCIATION_GATEWAY_URL")
    token = environ.get("SHENBAN_PRONUNCIATION_GATEWAY_TOKEN")
    return GatewayTransport(url, token, failure=unavailable, denied=denied) if url and token else None


def approval(transport: GatewayTransport, source: Source, now: datetime) -> Policy | None:
    target = source.target
    if target is None or source.age_years is None:
        return None
    material = MaterialRef(content_version_id=target.content_version_id, item_id=target.item_id, kind=target.kind)
    receipt = transport.post("pronunciation/policy", material, PolicyReceipt, verify=True)
    approved = receipt.policy
    if receipt.material != material:
        raise unavailable()
    if (
        not receipt.processing_allowed
        or approved is None
        or not approved.verified_at <= now < approved.valid_until
        or not approved.min_age_years <= source.age_years <= approved.max_age_years
    ):
        return None
    return approved


def project(
    source: Source,
    *,
    policy: Policy | None = None,
    receipt: Evaluation | None = None,
    reason: Reason | None = None,
    retry: bool = False,
) -> Feedback:
    model = None
    if receipt is not None and receipt.score is not None and policy is not None:
        targets = {target.target_id: target for target in policy.targets}
        model = ScoredFeedback(
            evaluation_id=receipt.evaluation_id,
            evaluated_at=receipt.observed_at,
            model_version_id=policy.model_version_id,
            model_label=policy.model_label,
            policy_version_id=policy.policy_version_id,
            validation_report_id=policy.validation_report_id,
            professional_approval_id=policy.professional_approval_id,
            scale_min=policy.scale_min,
            scale_max=policy.scale_max,
            scale_label=policy.scale_label,
            score=receipt.score,
            segments=tuple(
                Advice(
                    **segment.model_dump(),
                    label=targets[segment.target_id].label,
                    suggestion=targets[segment.target_id].suggestion,
                    syllable_demo_asset_id=source.demo_asset(targets[segment.target_id]),
                )
                for segment in receipt.segments
            ),
        )
    recording = source.recording.view if source.recording is not None else None
    return Feedback(
        **source.ref.model_dump(),
        attempt_status=source.attempt.status,
        recording_id=UUID(recording.recording_id) if recording else None,
        recording_duration_ms=recording.duration_ms if recording else None,
        evaluation_status="scored" if model else "unscored",
        reason=None
        if model
        else source.reason or (receipt.reason if receipt else None) or reason or "EVIDENCE_UNAVAILABLE",
        can_request_evaluation=retry and source.child_session and model is None,
        receipt_id=receipt.evaluation_id if receipt is not None else None,
        evaluation=model,
    )


def validate(receipt: Evaluation, request: EvaluationRequest, policy: Policy, now: datetime) -> None:
    points = {item.target_id for item in policy.targets}
    errors = receipt.error_breakdown
    if (
        receipt.request != request
        or not policy.verified_at <= receipt.observed_at < policy.valid_until
        or receipt.observed_at > now
        or (receipt.score is not None and not policy.scale_min <= receipt.score <= policy.scale_max)
        or (errors is not None and errors.classification_version != policy.error_classification_version)
        or len({item.target_id for item in receipt.segments}) != len(receipt.segments)
        or any(item.target_id not in points or item.end_ms > request.source.duration_ms for item in receipt.segments)
    ):
        raise unavailable()


def previous(
    conn: sqlite3.Connection,
    source: Source,
    policy: Policy,
    operation: UUID | None = None,
) -> Evaluation | None:
    if operation is not None:
        existing = conn.execute(
            "SELECT receipt_json FROM product_pronunciation_evaluations WHERE operation_id=?",
            (str(operation),),
        ).fetchone()
        if existing is not None:
            receipt = Evaluation.model_validate_json(existing[0])
            if receipt.request.source != source.target or receipt.request.policy_version_id != policy.policy_version_id:
                raise ProductError(409, "IDEMPOTENCY_MISMATCH", "评估操作编号已用于其他练习或模型版本")
            return receipt
    row = conn.execute(
        "SELECT receipt_json FROM product_pronunciation_evaluations "
        "WHERE attempt_id=? AND policy_version_id=? AND (?=0 OR outcome='scored') "
        "ORDER BY (outcome='scored') DESC,recorded_at DESC LIMIT 1",
        (str(source.ref.attempt_id), str(policy.policy_version_id), int(operation is not None)),
    ).fetchone()
    return Evaluation.model_validate_json(row[0]) if row is not None else None


class Pronunciation:
    def __init__(self, access: ProductAccess, catalog: ContentCatalog, media: RecordingMediaAccess) -> None:
        self.access = access
        self.sources = PracticeSource(access, catalog, media)
        with connect(access.settings) as conn:
            conn.executescript(SCHEMA)

    def syllable_audio(
        self,
        session: ActiveSession,
        training_id: UUID,
        attempt_id: UUID,
        evaluation_id: UUID,
        target_id: UUID,
        asset_id: UUID,
    ) -> bytes:
        feedback = self.read(session, training_id, attempt_id)
        evaluation = feedback.evaluation
        if (
            evaluation is None
            or evaluation.evaluation_id != evaluation_id
            or not any(
                part.target_id == target_id and part.syllable_demo_asset_id == asset_id for part in evaluation.segments
            )
        ):
            raise ProductError(404, "RESOURCE_NOT_FOUND", "当前评估没有可播放的已审核音节示范")
        mime, payload = self.sources.catalog.asset(session, feedback.content_version_id, asset_id)
        try:
            if mime != "audio/wav":
                raise ValueError("音节示范必须使用 WAV")
            validate_media(payload, mime)
        except ValueError:
            raise ProductError(503, "SERVICE_UNAVAILABLE", "音节示范音频暂时无法核验", retryable=True) from None
        with transaction(self.access.settings) as conn:
            current = self.sources.read(conn, session, training_id, attempt_id, self.access.clock())
            if (
                current.target is None
                or current.target.recording_id != feedback.recording_id
                or current.ref.content_version_id != feedback.content_version_id
                or current.ref.item_id != feedback.item_id
                or not any((demo.target_id, demo.asset_id) == (target_id, asset_id) for demo in current.syllable_demos)
            ):
                raise ProductError(404, "RESOURCE_NOT_FOUND", "当前评估的音节示范已失效")
        return payload

    def read(
        self,
        session: ActiveSession,
        training_id: UUID,
        attempt_id: UUID,
        operation: UUID | None = None,
    ) -> Feedback:
        with transaction(self.access.settings) as conn:
            source = self.sources.read(
                conn,
                session,
                training_id,
                attempt_id,
                self.access.clock(),
                write=operation is not None,
            )
        transport = gateway()
        if source.target is None or transport is None:
            return project(source, reason="SCORER_UNAVAILABLE")
        try:
            policy = approval(transport, source, self.access.clock())
        except ProductError as error:
            if error.status == 503:
                return project(source, reason="SCORER_UNAVAILABLE", retry=True)
            if error.status == 403:
                return project(source, reason="POLICY_UNAVAILABLE")
            raise
        if policy is None:
            return project(source, reason="POLICY_UNAVAILABLE")

        with transaction(self.access.settings) as conn:
            current = self.sources.read(
                conn,
                session,
                training_id,
                attempt_id,
                self.access.clock(),
                write=operation is not None,
            )
            if current.target != source.target or current.age_years != source.age_years:
                return project(current, reason="EVIDENCE_UNAVAILABLE")
            stored = previous(conn, current, policy, operation)
        if stored is not None and stored.request.source == source.target:
            self.validate_stored(stored, policy)
            return project(current, policy=policy, receipt=stored, retry=stored.reason == "SCORER_UNAVAILABLE")
        if operation is None:
            return project(current, retry=True)

        body = EvaluationRequest(
            source=source.target,
            operation_id=operation,
            policy_version_id=policy.policy_version_id,
            model_version_id=policy.model_version_id,
        )
        try:
            receipt = transport.post("pronunciation/evaluate", body, Evaluation, verify=True)
            validate(receipt, body, policy, self.access.clock())
            fresh = approval(transport, source, self.access.clock())
        except ProductError as error:
            if error.status == 503:
                return project(current, reason="SCORER_UNAVAILABLE", retry=True)
            if error.status == 403:
                return project(current, reason="POLICY_UNAVAILABLE")
            raise
        if fresh != policy:
            return project(current, reason="POLICY_UNAVAILABLE")
        with transaction(self.access.settings, write=True) as conn:
            now = self.access.clock()
            current = self.sources.read(conn, session, training_id, attempt_id, now, write=True)
            if current.target != source.target or current.age_years != source.age_years or now >= policy.valid_until:
                return project(current, reason="EVIDENCE_UNAVAILABLE")
            current_receipt = previous(conn, current, policy, operation)
            if current_receipt is not None and current_receipt.request.source == source.target:
                receipt = current_receipt
                self.validate_stored(receipt, policy)
            else:
                conn.execute(
                    "INSERT INTO product_pronunciation_evaluations "
                    "(operation_id,attempt_id,recording_id,policy_version_id,outcome,receipt_json,recorded_at) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (
                        str(operation),
                        str(attempt_id),
                        str(source.target.recording_id),
                        str(policy.policy_version_id),
                        receipt.status,
                        receipt.model_dump_json(),
                        now.timestamp(),
                    ),
                )
            return project(current, policy=policy, receipt=receipt, retry=receipt.reason == "SCORER_UNAVAILABLE")

    def validate_stored(self, stored: Evaluation, policy: Policy) -> None:
        now = self.access.clock()
        if (
            stored.request.policy_version_id != policy.policy_version_id
            or stored.request.model_version_id != policy.model_version_id
            or now >= policy.valid_until
        ):
            raise unavailable()
        validate(stored, stored.request, policy, now)
