import sqlite3
from base64 import b64decode, urlsafe_b64encode
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Self
from uuid import UUID, uuid4

from pydantic import AwareDatetime

from shenban.product.assessment_scales.models import ScaleSnapshot
from shenban.product.assessments.authority import TherapistScope
from shenban.product.assessments.models import Assessment, AssessmentAnswer, AssessmentStatus, invalid
from shenban.product.audit_schema import AuditDiff
from shenban.product.errors import ApiModel, ProductError


@dataclass(frozen=True)
class StoredAssessment:
    assessment: Assessment
    snapshot: ScaleSnapshot


@dataclass(frozen=True)
class AssessmentPage:
    records: tuple[Assessment, ...]
    next_cursor: str | None


class ListScope(ApiModel):
    actor_id: UUID
    org_id: UUID
    child_id: UUID
    status: AssessmentStatus | None


class ListCursor(ApiModel):
    scope: ListScope
    created_at: AwareDatetime
    assessment_id: UUID

    @classmethod
    def read(cls, value: str, scope: ListScope) -> Self:
        try:
            position = cls.model_validate_json(b64decode(value, altchars=b"-_", validate=True))
            if position.scope != scope:
                raise ValueError
            return position
        except ValueError:
            raise invalid("cursor", "分页范围已变化，请重新读取评估任务") from None

    def encode(self) -> str:
        return urlsafe_b64encode(self.model_dump_json().encode()).decode()


def row_assessment(row: sqlite3.Row) -> Assessment:
    return Assessment(
        assessment_id=row["assessment_id"],
        child_id=row["child_id"],
        org_id=row["org_id"],
        type=row["assessment_type"],
        scale_version_id=row["scale_version_id"],
        scale_title=row["scale_title"],
        scale_kind=row["scale_kind"],
        reason=row["reason"],
        status=row["status"],
        cursor=row["cursor"],
        revision=row["revision"],
        created_by=row["created_by"],
        created_at=datetime.fromtimestamp(row["created_at"], UTC),
        updated_at=datetime.fromtimestamp(row["updated_at"], UTC),
        cancel_reason=row["cancel_reason"],
        report_id=row["report_id"],
    )


def page(conn: sqlite3.Connection, scope: ListScope, limit: int, cursor: str | None) -> AssessmentPage:
    next_page = ListCursor.read(cursor, scope) if cursor is not None else None
    before_time = next_page.created_at.timestamp() if next_page else None
    before_id = str(next_page.assessment_id) if next_page else None
    rows = conn.execute(
        "SELECT * FROM product_assessments WHERE child_id=? AND org_id=? AND (? IS NULL OR status=?) "
        "AND (? IS NULL OR (created_at,assessment_id)<(?,?)) "
        "ORDER BY created_at DESC,assessment_id DESC LIMIT ?",
        (
            str(scope.child_id),
            str(scope.org_id),
            scope.status,
            scope.status,
            before_time,
            before_time,
            before_id,
            limit + 1,
        ),
    ).fetchall()
    records = tuple(row_assessment(row) for row in rows[:limit])
    following = None
    if len(rows) > limit:
        last = records[-1]
        following = ListCursor(scope=scope, created_at=last.created_at, assessment_id=last.assessment_id).encode()
    return AssessmentPage(records, following)


def count_pending(conn: sqlite3.Connection, org_id: UUID, child_id: UUID) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM product_assessments "
        "WHERE org_id=? AND child_id=? AND status IN ('pending','in_progress','paused')",
        (str(org_id), str(child_id)),
    ).fetchone()[0]


def find(conn: sqlite3.Connection, org_id: UUID, assessment_id: UUID) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM product_assessments WHERE org_id=? AND assessment_id=?",
        (str(org_id), str(assessment_id)),
    ).fetchone()
    if row is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前机构可访问的评估任务")
    return row


def stored(row: sqlite3.Row) -> StoredAssessment:
    return StoredAssessment(row_assessment(row), ScaleSnapshot.model_validate_json(row["scale_snapshot_json"]))


def row_answer(row: sqlite3.Row, assessment_id: UUID) -> AssessmentAnswer:
    return AssessmentAnswer(
        assessment_id=assessment_id,
        question_id=row["question_id"],
        score=row["score"],
        observation=row["observation"],
        recording_id=row["recording_id"],
        revision=row["revision"],
    )


def answers(conn: sqlite3.Connection, assessment_id: UUID) -> tuple[AssessmentAnswer, ...]:
    rows = conn.execute(
        "SELECT * FROM product_assessment_answers WHERE assessment_id=? ORDER BY question_id",
        (str(assessment_id),),
    )
    return tuple(row_answer(row, assessment_id) for row in rows)


def selected_answer(conn: sqlite3.Connection, assessment_id: UUID, question_id: UUID) -> AssessmentAnswer | None:
    row = conn.execute(
        "SELECT * FROM product_assessment_answers WHERE assessment_id=? AND question_id=?",
        (str(assessment_id), str(question_id)),
    ).fetchone()
    return row_answer(row, assessment_id) if row is not None else None


def store_answer(conn: sqlite3.Connection, item: AssessmentAnswer) -> None:
    conn.execute(
        "INSERT INTO product_assessment_answers (assessment_id,question_id,score,observation,recording_id,revision) "
        "VALUES (?,?,?,?,?,?) ON CONFLICT(assessment_id,question_id) DO UPDATE SET "
        "score=excluded.score,observation=excluded.observation,recording_id=excluded.recording_id,"
        "revision=excluded.revision",
        (
            str(item.assessment_id),
            str(item.question_id),
            item.score,
            item.observation,
            str(item.recording_id) if item.recording_id is not None else None,
            item.revision,
        ),
    )


def insert(conn: sqlite3.Connection, assessment: Assessment, scale: ScaleSnapshot) -> None:
    conn.execute(
        "INSERT INTO product_assessments (assessment_id,child_id,org_id,assessment_type,scale_version_id,"
        "scale_title,scale_kind,scale_snapshot_json,reason,status,cursor,revision,created_by,created_at,updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,'pending',?,1,?,?,?)",
        (
            str(assessment.assessment_id),
            str(assessment.child_id),
            str(assessment.org_id),
            assessment.type,
            str(assessment.scale_version_id),
            assessment.scale_title,
            assessment.scale_kind,
            scale.model_dump_json(by_alias=True),
            assessment.reason,
            str(assessment.cursor) if assessment.cursor is not None else None,
            str(assessment.created_by),
            assessment.created_at.timestamp(),
            assessment.updated_at.timestamp(),
        ),
    )


def update_task(conn: sqlite3.Connection, assessment: Assessment, expected_revision: int) -> None:
    rows = conn.execute(
        "UPDATE product_assessments SET status=?,cancel_reason=?,updated_at=?,revision=?,cursor=?,report_id=? "
        "WHERE assessment_id=? AND child_id=? AND org_id=? AND revision=?",
        (
            assessment.status,
            assessment.cancel_reason,
            assessment.updated_at.timestamp(),
            assessment.revision,
            str(assessment.cursor) if assessment.cursor is not None else None,
            str(assessment.report_id) if assessment.report_id is not None else None,
            str(assessment.assessment_id),
            str(assessment.child_id),
            str(assessment.org_id),
            expected_revision,
        ),
    ).rowcount
    if rows != 1:
        raise sqlite3.IntegrityError("评估任务未写入已核对的版本")


def operation_row(
    conn: sqlite3.Connection,
    scope: TherapistScope,
    child_id: UUID,
    operation: UUID,
    digest: str,
) -> sqlite3.Row | None:
    actor = scope.identity
    row: sqlite3.Row | None = conn.execute(
        "SELECT org_id,child_id,identity_provider,identity_subject,request_digest,assessment_id,result_json "
        "FROM product_assessment_operations WHERE actor_id=? AND operation_id=?",
        (actor.user_id, str(operation)),
    ).fetchone()
    if row is None:
        return None
    expected = (str(scope.org_id), str(child_id), actor.identity_provider, actor.identity_subject, digest)
    if tuple(row)[:5] != expected:
        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "此操作编号已用于其他评估提交")
    return row


def receipt(
    conn: sqlite3.Connection,
    scope: TherapistScope,
    child_id: UUID,
    operation: UUID,
    digest: str,
) -> Assessment | None:
    row = operation_row(conn, scope, child_id, operation, digest)
    if row is None:
        return None
    result = Assessment.model_validate_json(row["result_json"])
    if (result.org_id, result.child_id, str(result.assessment_id)) != (scope.org_id, child_id, row["assessment_id"]):
        raise sqlite3.IntegrityError("评估回执与申请范围不一致")
    return result


def task_receipt[T: ApiModel](
    conn: sqlite3.Connection,
    scope: TherapistScope,
    assessment: Assessment,
    operation: UUID,
    digest: str,
    model: type[T],
) -> T | None:
    row = operation_row(conn, scope, assessment.child_id, operation, digest)
    if row is None:
        return None
    if row["assessment_id"] != str(assessment.assessment_id):
        raise sqlite3.IntegrityError("评估回执属于其他任务")
    return model.model_validate_json(row["result_json"])


def remember(
    conn: sqlite3.Connection,
    scope: TherapistScope,
    assessment: Assessment,
    operation: UUID,
    digest: str,
    action: str,
    request_id: str,
) -> None:
    fields: tuple[str, ...] = ("status", "scaleVersionId") if action == "created" else ("status",)
    if action == "cancelled":
        fields += ("cancelReason",)
    write_outcome(conn, scope, assessment, operation, digest, action, request_id, assessment, fields)


def write_outcome(
    conn: sqlite3.Connection,
    scope: TherapistScope,
    assessment: Assessment,
    operation: UUID,
    digest: str,
    action: str,
    request_id: str,
    response: ApiModel,
    fields: tuple[str, ...],
) -> None:
    actor = scope.identity
    identifiers = (str(assessment.child_id), str(assessment.org_id), str(assessment.assessment_id))
    conn.execute(
        "INSERT INTO product_assessment_operations (actor_id,operation_id,child_id,org_id,assessment_id,"
        "identity_provider,identity_subject,request_digest,result_json) VALUES (?,?,?,?,?,?,?,?,?)",
        (
            actor.user_id,
            str(operation),
            *identifiers,
            actor.identity_provider,
            actor.identity_subject,
            digest,
            response.model_dump_json(by_alias=True),
        ),
    )
    conn.execute(
        "INSERT INTO product_audit_events (audit_id,actor_id,child_id,org_id,resource_type,resource_id,"
        "action,diff,purpose,request_id,server_time,result) "
        "VALUES (?,?,?,?,'assessment',?,?,?,'service',?,?,'success')",
        (
            str(uuid4()),
            actor.user_id,
            *identifiers,
            f"assessment.{action}",
            AuditDiff(fields=fields, revision=assessment.revision).model_dump_json(),
            request_id,
            scope.now.timestamp(),
        ),
    )
