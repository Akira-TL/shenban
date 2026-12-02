import hashlib
import sqlite3
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BeforeValidator, Field

from shenban.product.audit_schema import AuditDiff
from shenban.product.child_workspace.access import ActivityAuthority
from shenban.product.errors import ProductError
from shenban.product.expression_exports.repository import invalidate_record_exports
from shenban.product.expression_records.repository import by_id
from shenban.product.expression_records.service import ExpressionRecords, missing
from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.expression_sessions.repository import transaction
from shenban.product.identity.models import ActiveSession
from shenban.product.recovery.events import ExpressionRecordErasure
from shenban.product.recovery.ledger import deletion_transaction, remember_record
from shenban.product.scenes.models import Revision, normalized_text

RemovalReason = Annotated[str, BeforeValidator(normalized_text), Field(min_length=1, max_length=200)]


class RemoveRecord(FrozenModel):
    reason: RemovalReason
    expected_revision: Revision


class RecordRemovalAccepted(FrozenModel):
    deletion_job_id: UUID


class RemovalSnapshot(FrozenModel):
    action: Literal["expression_record_removal"] = "expression_record_removal"
    record_id: UUID
    expected_revision: Revision


class RecordRemovalJob(FrozenModel):
    job_id: UUID
    child_id: UUID
    created_by: UUID
    kind: Literal["deletion"] = "deletion"
    input_snapshot: RemovalSnapshot
    status: Literal["succeeded"] = "succeeded"
    result_ref: UUID
    invalidated_exports: Annotated[int, Field(ge=0)]
    created_at: AwareDatetime
    updated_at: AwareDatetime
    revision: Literal[1] = 1


def binding(scope: ActivityAuthority) -> tuple[str, int, str, int]:
    return scope.relationship_id, scope.relationship_revision, scope.consent_id, scope.consent_revision


def require_binding(row: sqlite3.Row, scope: ActivityAuthority) -> None:
    if (
        row["relationship_id"],
        row["relationship_revision"],
        row["consent_id"],
        row["consent_revision"],
    ) != binding(scope):
        raise missing()


def record_audit(connection: sqlite3.Connection, job: RecordRemovalJob, request_id: str) -> None:
    diff = AuditDiff(
        fields=("status", "deletionJobId", "invalidatedExports"), revision=job.input_snapshot.expected_revision + 1
    )
    connection.execute(
        "INSERT INTO product_audit_events (audit_id,actor_id,child_id,resource_type,resource_id,action,diff,"
        "purpose,request_id,server_time,result) VALUES "
        "(?,?,?,'expression_record',?,'expression_record.removed',?,'service',?,?,'success')",
        (
            str(uuid4()),
            str(job.created_by),
            str(job.child_id),
            str(job.result_ref),
            diff.model_dump_json(by_alias=True),
            request_id,
            job.created_at.timestamp(),
        ),
    )


class ExpressionRecordRemovals:
    def __init__(self, records: ExpressionRecords) -> None:
        self.records = records
        self.access = records.access

    def submit(
        self, session: ActiveSession, identifier: UUID, body: RemoveRecord, key: UUID, request_id: str
    ) -> RecordRemovalAccepted:
        digest = hashlib.sha256(body.model_dump_json().encode()).hexdigest()
        with deletion_transaction(self.access.settings) as connection:
            restored = connection.execute(
                "SELECT command_json FROM product_expression_recovery_sessions "
                "WHERE removal_actor_id=? AND removal_operation_id=? AND applied=1",
                (session.identity.user_id, str(key)),
            ).fetchone()
            if restored is not None:
                event = self.restored_event(connection, session, restored[0])
                if (event.record_id, event.request_digest) != (identifier, digest):
                    raise ProductError(409, "IDEMPOTENCY_MISMATCH", "此操作编号已用于不同的表达记录删除。")
                return RecordRemovalAccepted(deletion_job_id=event.job_id)
            scope = self.records.record_scope(connection, session, identifier)
            actor = scope.activity.actor_id
            cursor = connection.cursor()
            cursor.row_factory = sqlite3.Row
            replay = cursor.execute(
                "SELECT * FROM product_expression_record_deletions WHERE actor_id=? AND operation_id=?",
                (actor, str(key)),
            ).fetchone()
            if replay is not None:
                if (replay["record_id"], replay["request_digest"]) != (str(identifier), digest):
                    raise ProductError(409, "IDEMPOTENCY_MISMATCH", "此操作编号已用于不同的表达记录删除。")
                require_binding(replay, scope)
                return RecordRemovalAccepted(deletion_job_id=replay["job_id"])
            item = by_id(connection, scope, identifier)
            if item is None:
                raise missing()
            record = item.view
            if record.revision != body.expected_revision:
                raise ProductError(
                    409, "REVISION_CONFLICT", "这条表达记录已有新版本，请重新核对。", current_revision=record.revision
                )
            now = self.access.clock()
            job = RecordRemovalJob(
                job_id=uuid4(),
                child_id=record.child_id,
                created_by=UUID(actor),
                result_ref=identifier,
                input_snapshot=RemovalSnapshot(record_id=identifier, expected_revision=body.expected_revision),
                invalidated_exports=invalidate_record_exports(connection, record.child_id, identifier, now),
                created_at=now,
                updated_at=now,
            )
            connection.execute(
                "INSERT INTO product_expression_record_deletions (job_id,record_id,session_id,child_id,actor_id,"
                "operation_id,request_digest,relationship_id,relationship_revision,consent_id,consent_revision,"
                "expected_revision,reason,invalidated_exports,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    str(job.job_id),
                    str(identifier),
                    str(record.session_id),
                    str(record.child_id),
                    actor,
                    str(key),
                    digest,
                    *binding(scope),
                    body.expected_revision,
                    body.reason,
                    job.invalidated_exports,
                    now.timestamp(),
                ),
            )
            record_audit(connection, job, request_id)
            remember_record(connection, job.job_id)
            return RecordRemovalAccepted(deletion_job_id=job.job_id)

    def job(self, session: ActiveSession, identifier: UUID) -> RecordRemovalJob | None:
        with transaction(self.access.settings) as connection:
            cursor = connection.cursor()
            cursor.row_factory = sqlite3.Row
            row = cursor.execute(
                "SELECT * FROM product_expression_record_deletions WHERE actor_id=? AND job_id=?",
                (session.identity.user_id, str(identifier)),
            ).fetchone()
            if row is None:
                return self.restored_job(connection, session, identifier)
            scope = self.records.record_scope(connection, session, UUID(row["record_id"]))
            require_binding(row, scope)
            completed = datetime.fromtimestamp(row["created_at"], UTC)
            return RecordRemovalJob(
                job_id=identifier,
                child_id=row["child_id"],
                created_by=row["actor_id"],
                result_ref=row["record_id"],
                input_snapshot=RemovalSnapshot(record_id=row["record_id"], expected_revision=row["expected_revision"]),
                invalidated_exports=row["invalidated_exports"],
                created_at=completed,
                updated_at=completed,
            )

    def restored_event(
        self, connection: sqlite3.Connection, session: ActiveSession, payload: str
    ) -> ExpressionRecordErasure:
        entry = ExpressionRecordErasure.model_validate_json(payload)
        try:
            scope = self.records.scope(connection, session, str(entry.child_id))
        except ProductError as error:
            if error.status in (403, 404):
                raise missing() from None
            raise
        if (
            (
                str(entry.owner.relationship_id),
                entry.owner.relationship_revision,
                str(entry.consent_id),
                entry.consent_revision,
            )
            != binding(scope)
            or str(entry.owner.family_id) != scope.activity.family_id
            or str(entry.owner.actor_id) != scope.activity.actor_id
        ):
            raise missing()
        return entry

    def restored_job(
        self, connection: sqlite3.Connection, session: ActiveSession, identifier: UUID
    ) -> RecordRemovalJob | None:
        row = connection.execute(
            "SELECT command_json FROM product_expression_recovery_sessions "
            "WHERE removal_actor_id=? AND job_id=? AND applied=1",
            (session.identity.user_id, str(identifier)),
        ).fetchone()
        if row is None:
            return None
        entry = self.restored_event(connection, session, row[0])
        return RecordRemovalJob(
            job_id=entry.job_id,
            child_id=entry.child_id,
            created_by=entry.owner.actor_id,
            result_ref=entry.record_id,
            input_snapshot=RemovalSnapshot(record_id=entry.record_id, expected_revision=entry.expected_revision),
            invalidated_exports=0,
            created_at=entry.created_at,
            updated_at=entry.created_at,
        )
