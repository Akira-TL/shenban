import hashlib
import sqlite3
from uuid import UUID, uuid4

from shenban.product.audit_schema import AuditDiff
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.models import ExpressionSession, FrozenModel, Text, candidate_ids
from shenban.product.expression_sessions.repository import append_version, transaction
from shenban.product.expression_sessions.service import ExpressionSessions
from shenban.product.identity.models import ActiveSession
from shenban.product.scenes.models import Revision

SCHEMA = """
CREATE TABLE IF NOT EXISTS product_expression_records (
    record_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL UNIQUE REFERENCES product_expression_sessions(session_id),
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    created_by TEXT NOT NULL REFERENCES identity_users(user_id),
    raw_text TEXT,
    duration_ms INTEGER,
    recording_id TEXT REFERENCES product_recordings(recording_id),
    occurred_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS product_expression_records_child
    ON product_expression_records(child_id,occurred_at,record_id);
CREATE TABLE IF NOT EXISTS product_expression_record_versions (
    record_id TEXT NOT NULL REFERENCES product_expression_records(record_id),
    revision INTEGER NOT NULL,
    confirmed_revision INTEGER NOT NULL,
    confirmed_text TEXT NOT NULL,
    text_hash TEXT NOT NULL,
    category TEXT NOT NULL CHECK(category IN ('daily','training','custom')),
    selected_candidate_id TEXT,
    committed_at REAL NOT NULL,
    PRIMARY KEY(record_id,revision)
);
CREATE TABLE IF NOT EXISTS product_expression_confirm_operations (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    session_id TEXT NOT NULL REFERENCES product_expression_sessions(session_id),
    request_digest TEXT NOT NULL,
    record_id TEXT NOT NULL REFERENCES product_expression_records(record_id),
    confirmed_revision INTEGER NOT NULL,
    text_hash TEXT NOT NULL,
    PRIMARY KEY(actor_id,operation_id)
);
CREATE TRIGGER IF NOT EXISTS product_expression_record_evidence_no_update
    BEFORE UPDATE ON product_expression_records BEGIN
    SELECT RAISE(ABORT, 'expression record source is immutable');
END;
CREATE TRIGGER IF NOT EXISTS product_expression_record_version_no_update
    BEFORE UPDATE ON product_expression_record_versions BEGIN
    SELECT RAISE(ABORT, 'expression record version is immutable');
END;
"""


class ConfirmationInput(FrozenModel):
    confirmed_text: Text
    selected_candidate_id: UUID | None = None
    expected_revision: Revision


class ConfirmationReceipt(FrozenModel):
    confirmed_revision: Revision
    record_id: UUID
    text_hash: str


def write_record(
    connection: sqlite3.Connection, view: ExpressionSession, receipt: ConfirmationReceipt, candidate: UUID | None
) -> None:
    identifier = str(receipt.record_id)
    snapshot = view.recording_snapshot
    connection.execute(
        "INSERT INTO product_expression_records "
        "(record_id,session_id,child_id,created_by,raw_text,duration_ms,recording_id,occurred_at) "
        "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(record_id) DO NOTHING",
        (
            identifier,
            str(view.session_id),
            str(view.child_id),
            str(view.created_by),
            view.raw_text,
            snapshot.duration_ms if snapshot else None,
            str(snapshot.recording_id) if snapshot else None,
            view.updated_at.timestamp(),
        ),
    )
    prior = connection.execute(
        "SELECT revision,category FROM product_expression_record_versions "
        "WHERE record_id=? ORDER BY revision DESC LIMIT 1",
        (identifier,),
    ).fetchone()
    revision, category = (prior[0] + 1, prior[1]) if prior else (1, "daily")
    connection.execute(
        "INSERT INTO product_expression_record_versions "
        "(record_id,revision,confirmed_revision,confirmed_text,text_hash,category,selected_candidate_id,committed_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (
            identifier,
            revision,
            receipt.confirmed_revision,
            view.confirmed_text,
            receipt.text_hash,
            category,
            str(candidate) if candidate else None,
            view.updated_at.timestamp(),
        ),
    )


def audit_confirmation(connection: sqlite3.Connection, view: ExpressionSession, request_id: str) -> None:
    diff = AuditDiff(fields=("status", "confirmedRevision"), revision=view.revision)
    connection.execute(
        "INSERT INTO product_audit_events (audit_id,actor_id,org_id,child_id,resource_type,resource_id,action,diff,"
        "purpose,request_id,server_time,result) VALUES "
        "(?,?,NULL,?,'expression_session',?,'expression_session.confirmed',?,'service',?,?,'success')",
        (
            str(uuid4()),
            str(view.created_by),
            str(view.child_id),
            str(view.session_id),
            diff.model_dump_json(by_alias=True),
            request_id,
            view.updated_at.timestamp(),
        ),
    )


class ExpressionConfirmation:
    def __init__(self, expressions: ExpressionSessions) -> None:
        self.expressions = expressions
        with connect(expressions.access.settings) as connection:
            connection.executescript(SCHEMA)

    def confirm(
        self, session: ActiveSession, identifier: UUID, body: ConfirmationInput, key: UUID, request_id: str
    ) -> ConfirmationReceipt:
        digest = hashlib.sha256(body.model_dump_json().encode()).hexdigest()
        access = self.expressions.access
        with transaction(access.settings, write=True) as connection:
            current = self.expressions.owned(connection, session, identifier)
            actor, expression = str(current.created_by), str(identifier)
            used = connection.execute(
                "SELECT session_id,request_digest,record_id,confirmed_revision,text_hash "
                "FROM product_expression_confirm_operations WHERE actor_id=? AND operation_id=?",
                (actor, str(key)),
            ).fetchone()
            if used is not None:
                if used[:2] != (expression, digest):
                    raise ProductError(409, "IDEMPOTENCY_MISMATCH", "此确认标识已用于不同表达或文字")
                return ConfirmationReceipt(record_id=used[2], confirmed_revision=used[3], text_hash=used[4])
            if current.revision != body.expected_revision:
                raise ProductError(
                    409, "REVISION_CONFLICT", "当前表达已更新，请重新核对文字", current_revision=current.revision
                )
            if current.status not in ("awaiting_confirmation", "confirmed"):
                raise ProductError(409, "STATE_TRANSITION_INVALID", "当前表达还不能确认")
            if body.selected_candidate_id and body.selected_candidate_id not in candidate_ids(
                current.session_id, current.candidates
            ):
                raise ProductError(422, "VALIDATION_FAILED", "选中的候选不属于这次识别")
            found = connection.execute(
                "SELECT record_id FROM product_expression_records WHERE session_id=?", (expression,)
            ).fetchone()
            receipt = ConfirmationReceipt(
                record_id=UUID(found[0]) if found else uuid4(),
                confirmed_revision=current.revision + 1,
                text_hash=hashlib.sha256(body.confirmed_text.encode()).hexdigest(),
            )
            confirmed = ExpressionSession.model_validate(
                {
                    **current.model_dump(),
                    "status": "confirmed",
                    "confirmed_text": body.confirmed_text,
                    "confirmed_revision": receipt.confirmed_revision,
                    "revision": receipt.confirmed_revision,
                    "updated_at": access.clock(),
                }
            )
            append_version(connection, confirmed)
            write_record(connection, confirmed, receipt, body.selected_candidate_id)
            connection.execute(
                "INSERT INTO product_expression_confirm_operations "
                "(actor_id,operation_id,session_id,request_digest,record_id,confirmed_revision,text_hash) "
                "VALUES (?,?,?,?,?,?,?)",
                (
                    actor,
                    str(key),
                    expression,
                    digest,
                    str(receipt.record_id),
                    receipt.confirmed_revision,
                    receipt.text_hash,
                ),
            )
            audit_confirmation(connection, confirmed, request_id)
            return receipt
