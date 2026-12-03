import sqlite3
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from shenban.product.access import ProductAccess
from shenban.product.child_workspace.access import ChildActivity, denied
from shenban.product.contents.catalog import ContentCatalog
from shenban.product.contents.models import BookPage, PracticeItem, ScenarioStep
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.recording_uploads.models import PracticeRecordingRef, ReserveUpload
from shenban.product.recordings.access import RecordingMediaAccess, bound_consents
from shenban.product.recordings.files import open_recording
from shenban.product.recordings.repository import load_recording, require_ready
from shenban.product.training_practice.access import approved_material, require_practice_child
from shenban.product.training_practice.intervals import training_limit_reached
from shenban.product.training_practice.limits import deadline_for
from shenban.product.training_practice.store import stored_session


@dataclass(frozen=True)
class ExerciseTarget:
    session: sqlite3.Row
    child: ChildActivity
    item: PracticeItem | ScenarioStep | BookPage


def exercise_target(
    conn: sqlite3.Connection,
    access: ProductAccess,
    catalog: ContentCatalog,
    session: ActiveSession,
    training_id: UUID,
    item_id: UUID,
    now: datetime,
) -> ExerciseTarget:
    row = stored_session(conn, training_id)
    child = require_practice_child(conn, access, session, row["child_id"], now).activity
    if row["status"] != "active":
        raise ProductError(409, "STATE_TRANSITION_INVALID", "该训练会话已经结束")
    if row["task_instance_id"] is not None:
        running = conn.execute(
            "SELECT 1 FROM product_training_task_instances WHERE task_instance_id=? "
            "AND child_id=? AND content_version_id=? AND status='in_progress'",
            (row["task_instance_id"], child.child_id, row["content_version_id"]),
        ).fetchone()
        if running is None:
            raise ProductError(409, "STATE_TRANSITION_INVALID", "该训练任务当前不可提交练习")
    material = approved_material(catalog, conn, session, child, UUID(row["content_version_id"]), now)
    item = next((entry for entry in material.items if entry.item_id == item_id), None)
    if item is not None:
        return ExerciseTarget(row, child, item)
    page = next((entry for entry in material.pages if entry.page_id == item_id), None)
    if page is not None:
        return ExerciseTarget(row, child, page)
    raise ProductError(422, "VALIDATION_FAILED", "题目标识不属于这次训练的内容版本")


def authorize_practice_recording(
    conn: sqlite3.Connection,
    access: ProductAccess,
    session: ActiveSession,
    child_id: UUID,
    reference: PracticeRecordingRef,
    catalog: ContentCatalog,
    *,
    new_upload: bool = True,
    duration_ms: int | None = None,
) -> None:
    now = access.clock()
    target = exercise_target(conn, access, catalog, session, reference.training_session_id, reference.item_id, now)
    if target.child.child_id != str(child_id):
        raise denied()
    if new_upload:
        started_at = target.session["started_at"]
        deadline = deadline_for(conn, target.child.child_id, started_at)
        if deadline is not None:
            limit_ms = round((deadline.timestamp() - started_at) * 1000)
            if now >= deadline or (duration_ms is not None and duration_ms > limit_ms):
                raise training_limit_reached()


def require_practice_recording(
    conn: sqlite3.Connection,
    media: RecordingMediaAccess,
    session: ActiveSession,
    child: ChildActivity,
    recording_id: UUID,
    expected: PracticeRecordingRef,
    now: datetime,
    *,
    reserved_before: datetime | None = None,
) -> None:
    result = conn.execute(
        "SELECT u.request_json,u.created_at FROM recording_uploads u JOIN recording_processing_jobs j USING(upload_id) "
        "WHERE j.recording_id=? AND j.status='succeeded' AND u.state='ready' "
        "AND u.child_id=? AND u.actor_id=?",
        (str(recording_id), child.child_id, child.actor_id),
    ).fetchone()
    if result is None or ReserveUpload.model_validate_json(result["request_json"]).practice != expected:
        raise ProductError(422, "VALIDATION_FAILED", "录音缺少这次练习、题目和尝试的相同绑定")
    if reserved_before is not None and result["created_at"] >= reserved_before.timestamp():
        raise training_limit_reached()
    record = load_recording(conn, str(recording_id))
    media.upload_source(conn, record)
    permit = media.child_permit(conn, session, record, "service", None)
    bound_consents(record, permit)
    require_ready(record, now)
    open_recording(media.settings, record).close()


def failed_practice_recording(
    conn: sqlite3.Connection,
    child: ChildActivity,
    job_id: UUID,
    expected: PracticeRecordingRef,
    *,
    reserved_before: datetime | None = None,
) -> tuple[str, ...]:
    row = conn.execute(
        "SELECT u.request_json,u.created_at,j.error_code FROM recording_uploads u "
        "JOIN recording_processing_jobs j USING(upload_id) "
        "WHERE j.job_id=? AND j.status='failed' AND u.child_id=? AND u.actor_id=?",
        (str(job_id), child.child_id, child.actor_id),
    ).fetchone()
    if row is None or ReserveUpload.model_validate_json(row["request_json"]).practice != expected:
        raise ProductError(422, "VALIDATION_FAILED", "录音失败回执与这次练习或题目不一致")
    if reserved_before is not None and row["created_at"] >= reserved_before.timestamp():
        raise training_limit_reached()
    return (
        ("RECORDING_PROCESSING_FAILED", row["error_code"])
        if row["error_code"] is not None
        else ("RECORDING_PROCESSING_FAILED",)
    )
