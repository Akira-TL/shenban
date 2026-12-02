import sqlite3
from uuid import UUID

from shenban.product.child_workspace.access import ChildActivity
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.models import RecordingSnapshot
from shenban.product.identity.models import ActiveSession
from shenban.product.recordings.access import RecordingMediaAccess


def recording_snapshot(
    connection: sqlite3.Connection,
    media: RecordingMediaAccess,
    session: ActiveSession,
    scope: ChildActivity,
    recording_id: UUID,
) -> RecordingSnapshot:
    exists = connection.execute(
        "SELECT 1 FROM product_recordings WHERE recording_id = ? AND child_id = ? AND data_origin = ? AND purpose = ?",
        (str(recording_id), scope.child_id, scope.data_origin, "service"),
    ).fetchone()
    if exists is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有此儿童可用于表达的录音")
    view = media.metadata(session, str(recording_id), None)
    if (view.child_id, view.data_origin, view.purpose, view.status) != (
        scope.child_id,
        scope.data_origin,
        "service",
        "ready",
    ):
        raise ProductError(403, "GRANT_DENIED", "这份录音当前不能用于表达")
    return RecordingSnapshot(
        recording_id=recording_id, revision=view.revision, purpose="service", duration_ms=view.duration_ms
    )
