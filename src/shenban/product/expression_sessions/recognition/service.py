import sqlite3
from datetime import timedelta
from uuid import UUID, uuid4

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.models import ExpressionSession
from shenban.product.expression_sessions.recognition.models import InferenceAccepted, InferenceEngine, RecognitionJob
from shenban.product.expression_sessions.recognition.repository import (
    SCHEMA,
    audit,
    by_operation,
    child_of,
    conflict,
    lookup,
    missing,
)
from shenban.product.expression_sessions.repository import append_version, read_version, transaction
from shenban.product.expression_sessions.service import ExpressionSessions
from shenban.product.identity.models import ActiveSession
from shenban.product.recording_uploads.authority import request_binding

DEADLINE = timedelta(minutes=4)


def key_conflict() -> ProductError:
    return ProductError(409, "IDEMPOTENCY_MISMATCH", "此操作标识已用于不同的识别请求")


class ExpressionRecognition:
    def __init__(self, access: ProductAccess, expressions: ExpressionSessions, engine: InferenceEngine | None) -> None:
        self.access = access
        self.expressions = expressions
        self.engine = engine
        with connect(access.settings) as connection:
            connection.executescript(SCHEMA)

    def read(
        self, connection: sqlite3.Connection, session: ActiveSession, expression: UUID, *, media: bool = False
    ) -> ExpressionSession:
        child = child_of(connection, expression)
        scope = self.expressions.scope(connection, session, child)
        value = read_version(connection, scope, expression, original=False)
        if value.created_by != UUID(scope.activity.actor_id):
            raise missing()
        return self.expressions.read(connection, session, scope, expression, original=False) if media else value

    def job(self, session: ActiveSession, identifier: UUID) -> RecognitionJob | None:
        with transaction(self.access.settings) as connection:
            saved = lookup(connection, identifier)
            if saved is None:
                return None
            if saved.view.child_id != self.read(connection, session, saved.view.session_id).child_id:
                raise missing()
            return saved.view

    def enqueue(
        self,
        session: ActiveSession,
        target: UUID,
        expected: int,
        operation: UUID,
        request_id: str,
        *,
        retry: bool = False,
        reason: str | None = None,
    ) -> tuple[InferenceAccepted, int]:
        with transaction(self.access.settings, write=True) as connection:
            previous = lookup(connection, target) if retry else None
            if retry and previous is None:
                raise missing()
            expression_id = previous.view.session_id if previous else target
            current = self.read(connection, session, expression_id, media=True)
            actor = str(current.created_by)
            existing = by_operation(connection, actor, operation)
            parent_id = previous.view.job_id if previous else None
            if existing is not None:
                if (
                    existing.view.session_id,
                    existing.requested_revision,
                    existing.view.parent_job_id,
                    existing.retry_reason,
                ) != (
                    expression_id,
                    expected,
                    parent_id,
                    reason,
                ):
                    raise key_conflict()
                return InferenceAccepted(inference_job_id=existing.view.job_id), existing.recognition_revision
            if previous is not None:
                if previous.view.revision != expected:
                    raise conflict()
                valid = (
                    previous.view.status == "failed"
                    and current.status == "failed"
                    and current.inference_job_id == previous.view.job_id
                )
            else:
                if current.revision != expected:
                    raise conflict()
                valid = current.status == "submitted"
            if not valid or current.source != "audio" or current.recording_snapshot is None:
                raise ProductError(409, "STATE_TRANSITION_INVALID", "当前表达没有可以提交识别的录音")
            if (
                self.engine is None
                or not self.access.settings.allow_synthetic_data
                or current.data_origin != "synthetic"
            ):
                raise ProductError(503, "INFERENCE_UNAVAILABLE", "当前工作区未开放已获准的语音识别")
            authority = request_binding(connection, self.access, session, str(current.child_id), "service")
            identifier, now = uuid4(), self.access.clock()
            recognizing = ExpressionSession.model_validate(
                {
                    **current.model_dump(),
                    "status": "recognizing",
                    "inference_job_id": identifier,
                    "revision": current.revision + 1,
                    "updated_at": now,
                }
            )
            connection.execute(
                "INSERT INTO expression_recognition_jobs "
                "(job_id,session_id,actor_id,operation_id,requested_revision,recognition_revision,parent_job_id,"
                "retry_reason,authority_json,status,created_at,updated_at,deadline,revision,request_id) "
                "VALUES (?,?,?,?,?,?,?,?,?,'queued',?,?,?,?,?)",
                (
                    str(identifier),
                    str(expression_id),
                    actor,
                    str(operation),
                    expected,
                    recognizing.revision,
                    str(parent_id) if parent_id else None,
                    reason,
                    authority.model_dump_json(by_alias=True),
                    now.timestamp(),
                    now.timestamp(),
                    (now + DEADLINE).timestamp(),
                    1,
                    request_id,
                ),
            )
            append_version(connection, recognizing)
            audit(connection, recognizing, "expression_session.recognition_queued", request_id)
            return InferenceAccepted(inference_job_id=identifier), recognizing.revision

    def cancel(
        self,
        session: ActiveSession,
        expression: UUID,
        expected: int,
        operation: UUID,
        request_id: str,
    ) -> ExpressionSession:
        with transaction(self.access.settings, write=True) as connection:
            current = self.read(connection, session, expression)
            actor = str(current.created_by)
            past = connection.execute(
                "SELECT session_id,expected_revision FROM expression_recognition_cancellations "
                "WHERE actor_id=? AND operation_id=?",
                (actor, str(operation)),
            ).fetchone()
            if past is not None:
                if past != (str(expression), expected):
                    raise key_conflict()
                return current
            if current.revision != expected:
                raise conflict()
            if current.source != "audio" or current.confirmed_revision is not None or current.status == "cancelled":
                raise ProductError(409, "STATE_TRANSITION_INVALID", "当前表达无法通过识别入口取消")
            now = self.access.clock()
            cancelled = ExpressionSession.model_validate(
                {
                    **current.model_dump(),
                    "status": "cancelled",
                    "revision": current.revision + 1,
                    "updated_at": now,
                }
            )
            connection.execute(
                "UPDATE expression_recognition_jobs SET status='cancelled',revision=revision+1,"
                "updated_at=?,lease_id=NULL,lease_until=NULL WHERE session_id=? AND status IN ('queued','running')",
                (now.timestamp(), str(expression)),
            )
            append_version(connection, cancelled)
            connection.execute(
                "INSERT INTO expression_recognition_cancellations (actor_id,operation_id,session_id,expected_revision) "
                "VALUES (?,?,?,?)",
                (actor, str(operation), str(expression), expected),
            )
            audit(connection, cancelled, "expression_session.cancelled", request_id)
            return cancelled
