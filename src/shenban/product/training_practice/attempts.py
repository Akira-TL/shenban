import sqlite3
from datetime import datetime
from uuid import UUID

from pydantic import TypeAdapter

from shenban.product.access import ProductAccess
from shenban.product.contents.catalog import ContentCatalog
from shenban.product.contents.models import PracticeItem, ScenarioStep
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest
from shenban.product.recording_uploads.models import PracticeRecordingRef
from shenban.product.recordings.access import RecordingMediaAccess
from shenban.product.training_practice.access import require_practice_child
from shenban.product.training_practice.intervals import enforce_deadline, merge_intervals, validate_intervals
from shenban.product.training_practice.limits import deadline_for
from shenban.product.training_practice.models import AttemptStatus, SubmitAttempt, TrainingAttempt, WordBlockSelection
from shenban.product.training_practice.recordings import (
    ExerciseTarget,
    exercise_target,
    failed_practice_recording,
    require_practice_recording,
)
from shenban.product.training_practice.sentences import attempt_answer
from shenban.product.training_practice.store import INTERVALS, stored_session, transaction

REASONS = TypeAdapter(tuple[str, ...])
BLOCKS = TypeAdapter(WordBlockSelection)
ATTEMPTS = (
    "SELECT a.*,s.child_id,s.task_instance_id,s.content_version_id,w.word_block_ids,"
    "CASE WHEN r.status='ready' AND r.retention_until>? THEN a.recording_id ELSE NULL END AS accessible_recording_id "
    "FROM product_training_attempts a JOIN product_training_sessions s USING(training_session_id) "
    "LEFT JOIN product_recordings r USING(recording_id) "
    "LEFT JOIN product_training_sentence_attempts w USING(attempt_id)"
)


def attempt_view(row: sqlite3.Row, *, include_answer: bool = False) -> TrainingAttempt:
    reasons = REASONS.validate_json(row["reasons"])
    missing_audio = row["recording_id"] is not None and row["accessible_recording_id"] is None
    if missing_audio:
        reasons = (*reasons, "RECORDING_UNAVAILABLE")
    answer = row["answer"] if include_answer and not missing_audio and row["status"] == "unscored" else None
    return TrainingAttempt(
        attempt_id=row["attempt_id"],
        training_session_id=row["training_session_id"],
        child_id=row["child_id"],
        task_instance_id=row["task_instance_id"],
        content_version_id=row["content_version_id"],
        item_id=row["item_id"],
        recording_id=row["accessible_recording_id"],
        failed_recording_job_id=row["failed_recording_job_id"],
        answer=answer,
        word_block_ids=BLOCKS.validate_json(row["word_block_ids"]) if answer and row["word_block_ids"] else None,
        status=row["status"],
        reasons=reasons,
        active_intervals=INTERVALS.validate_json(row["active_intervals"]),
    )


def keep_attempt(
    conn: sqlite3.Connection,
    training: sqlite3.Row,
    body: SubmitAttempt,
    status: AttemptStatus,
    reasons: tuple[str, ...],
    digest: str,
    now: datetime,
    *,
    answer: str | None,
) -> None:
    training_id = training["training_session_id"]
    conn.execute(
        "INSERT INTO product_training_attempts "
        "(attempt_id,training_session_id,item_id,recording_id,failed_recording_job_id,answer,request_digest,status,"
        "reasons,active_intervals,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            str(body.attempt_id),
            training_id,
            str(body.item_id),
            str(body.recording_id) if body.recording_id is not None else None,
            str(body.failed_recording_job_id) if body.failed_recording_job_id is not None else None,
            answer,
            digest,
            status,
            REASONS.dump_json(reasons),
            INTERVALS.dump_json(body.active_intervals, by_alias=True),
            now.timestamp(),
        ),
    )
    if body.word_block_ids is not None:
        conn.execute(
            "INSERT INTO product_training_sentence_attempts (attempt_id,word_block_ids) VALUES (?,?)",
            (str(body.attempt_id), BLOCKS.dump_json(body.word_block_ids).decode()),
        )
    current = INTERVALS.validate_json(training["active_intervals"])
    intervals = merge_intervals((*current, *body.active_intervals))
    conn.execute(
        "UPDATE product_training_sessions SET active_intervals=?,effective_duration_ms=?,revision=revision+1 "
        "WHERE training_session_id=?",
        (
            INTERVALS.dump_json(intervals, by_alias=True),
            sum(entry.end_ms - entry.start_ms for entry in intervals),
            training_id,
        ),
    )


class TrainingAttempts:
    def __init__(self, access: ProductAccess, catalog: ContentCatalog) -> None:
        self.access = access
        self.catalog = catalog
        self.media = RecordingMediaAccess(access)

    def evaluate(
        self,
        conn: sqlite3.Connection,
        session: ActiveSession,
        training_id: UUID,
        target: ExerciseTarget,
        body: SubmitAttempt,
        now: datetime,
        *,
        answer: str | None,
        reserved_before: datetime | None = None,
    ) -> tuple[AttemptStatus, tuple[str, ...]]:
        if body.action == "skip":
            if isinstance(target.item, ScenarioStep) and not target.item.allow_skip:
                raise ProductError(422, "VALIDATION_FAILED", "该情景题目未获准跳过")
            return "skipped", ()
        reference = PracticeRecordingRef(
            training_session_id=training_id, item_id=body.item_id, attempt_id=body.attempt_id
        )
        if body.recording_id is not None:
            require_practice_recording(
                conn,
                self.media,
                session,
                target.child,
                body.recording_id,
                reference,
                now,
                reserved_before=reserved_before,
            )
            return "unscored", ("SCORING_UNAVAILABLE",)
        if body.failed_recording_job_id is not None:
            return "invalid", failed_practice_recording(
                conn, target.child, body.failed_recording_job_id, reference, reserved_before=reserved_before
            )
        if answer is None or (isinstance(target.item, PracticeItem) and target.item.kind != "sentence"):
            return "invalid", ("NO_RECORDING",)
        return "unscored", ("SCORING_UNAVAILABLE",)

    def submit(self, session: ActiveSession, training_id: UUID, body: SubmitAttempt) -> TrainingAttempt:
        with transaction(self.access.settings, write=True) as conn:
            now = self.access.clock()
            training = stored_session(conn, training_id)
            require_practice_child(conn, self.access, session, training["child_id"], now)
            digest = secret_digest(body.model_dump_json(by_alias=True))
            attempt_id = str(body.attempt_id)
            query = ATTEMPTS + " WHERE a.attempt_id=?"
            existing = conn.execute(query, (now.timestamp(), attempt_id)).fetchone()
            if existing is not None:
                if (existing["training_session_id"], existing["request_digest"]) != (str(training_id), digest):
                    raise ProductError(409, "IDEMPOTENCY_MISMATCH", "原尝试标识已用于其他内容或输入")
                return attempt_view(existing, include_answer=True)
            target = exercise_target(conn, self.access, self.catalog, session, training_id, body.item_id, now)
            answer = attempt_answer(target.item, body.answer, body.word_block_ids)
            validate_intervals(body.active_intervals, training["started_at"], now)
            deadline = deadline_for(conn, training["child_id"], training["started_at"])
            if deadline is not None:
                audio = body.recording_id is not None or body.failed_recording_job_id is not None
                enforce_deadline(body.active_intervals, training["started_at"], now, deadline, audio=audio)
            reserved_before = deadline if deadline is not None and now >= deadline else None
            status, reasons = self.evaluate(
                conn, session, training_id, target, body, now, answer=answer, reserved_before=reserved_before
            )
            keep_attempt(conn, training, body, status, reasons, digest, now, answer=answer)
            return attempt_view(conn.execute(query, (now.timestamp(), attempt_id)).fetchone(), include_answer=True)

    def read(self, session: ActiveSession, training_id: UUID) -> tuple[TrainingAttempt, ...]:
        with transaction(self.access.settings) as conn:
            training = stored_session(conn, training_id)
            now = self.access.clock()
            require_practice_child(conn, self.access, session, training["child_id"], now)
            rows = conn.execute(
                ATTEMPTS + " WHERE a.training_session_id=? ORDER BY a.created_at,a.rowid",
                (now.timestamp(), str(training_id)),
            )
            return tuple(attempt_view(entry, include_answer=True) for entry in rows)
