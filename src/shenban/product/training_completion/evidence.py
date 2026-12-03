import sqlite3
from datetime import datetime
from uuid import UUID

from shenban.product.child_workspace.access import ChildActivity
from shenban.product.contents.models import CompletionPolicy
from shenban.product.errors import FieldError, ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.recording_uploads.models import PracticeRecordingRef
from shenban.product.recordings.access import RecordingMediaAccess
from shenban.product.training_practice.recordings import require_practice_recording


def accepts_recording(
    conn: sqlite3.Connection,
    media: RecordingMediaAccess,
    session: ActiveSession,
    child: ChildActivity,
    row: sqlite3.Row,
    now: datetime,
) -> bool:
    if row["recording_id"] is None or row["status"] not in ("unscored", "valid"):
        return False
    reference = PracticeRecordingRef(
        training_session_id=row["training_session_id"], item_id=row["item_id"], attempt_id=row["attempt_id"]
    )
    try:
        require_practice_recording(conn, media, session, child, UUID(row["recording_id"]), reference, now)
    except ProductError as error:
        if error.status not in (403, 404, 410, 422):
            raise
        return False
    return True


def verify_items(
    conn: sqlite3.Connection,
    media: RecordingMediaAccess,
    session: ActiveSession,
    child: ChildActivity,
    training_id: UUID,
    policy: CompletionPolicy,
    now: datetime,
) -> tuple[int, int]:
    required = {str(item_id) for item_id in policy.required_item_ids}
    optional = {str(item_id) for item_id in policy.skippable_item_ids}
    included = required | optional
    completed: set[str] = set()
    skipped: set[str] = set()
    rows = conn.execute(
        "SELECT training_session_id,attempt_id,item_id,status,recording_id "
        "FROM product_training_attempts WHERE training_session_id=? AND status IN ('valid','unscored','skipped') "
        "ORDER BY created_at DESC,rowid DESC",
        (str(training_id),),
    )
    for row in rows:
        item = row["item_id"]
        if item not in included or item in completed:
            continue
        if row["status"] == "skipped":
            skipped.add(item)
        elif policy.evidence == "processed_recording":
            if accepts_recording(conn, media, session, child, row, now):
                completed.add(item)
        elif row["status"] == "valid":
            completed.add(item)
    missing = required - completed
    if missing or not completed:
        message = f"还有 {len(missing)} 项必练题缺少获准证据" if missing else "至少需要一项有获准证据的练习"
        field = FieldError(field="completionPolicy", code="TRAINING_INCOMPLETE", message=message)
        raise ProductError(409, "TRAINING_INCOMPLETE", message, (field,))
    return len(completed), len((skipped & optional) - completed)
