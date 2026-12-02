import sqlite3
from datetime import datetime
from uuid import UUID

from shenban.product.access import ProductAccess
from shenban.product.collections import repository
from shenban.product.collections.authority import CollectionScope, scope_for
from shenban.product.collections.models import CollectionView
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.recording_uploads.models import UploadBinding
from shenban.product.recordings.limits import duration_limit, pcm_size
from shenban.product.recordings.models import RecordingRecord
from shenban.product.recordings.repository import load_recording, require_ready


def missing() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "当前工作区无法读取这份采集批次或样本。")


def inactive() -> ProductError:
    return ProductError(409, "STATE_TRANSITION_INVALID", "这份采集草稿已经清除，不能继续处理或确认样本。")


def authorized_collection(
    connection: sqlite3.Connection, access: ProductAccess, session: ActiveSession, identifier: UUID, now: datetime
) -> tuple[CollectionScope, CollectionView]:
    child = connection.execute(
        "SELECT child_id FROM product_collections WHERE collection_id=?", (str(identifier),)
    ).fetchone()
    if child is None:
        raise missing()
    try:
        scope = scope_for(connection, access, session, UUID(child[0]), now)
    except ProductError as error:
        if error.status in (403, 404):
            raise missing() from None
        raise
    batch = repository.find(connection, scope, now, identifier=identifier)
    if batch is None:
        raise missing()
    return scope, batch


def attached_source(
    connection: sqlite3.Connection,
    authority: UploadBinding,
    identifier: UUID,
    now: datetime,
    *,
    revision: int | None = None,
) -> RecordingRecord:
    recording = load_recording(connection, str(identifier))
    view = recording.view
    if (
        view.child_id != authority.child_id
        or view.created_by != authority.actor_id
        or view.data_origin != authority.data_origin
        or view.purpose != authority.purpose
        or set(view.consent_ids) != {item.consent_id for item in authority.consent_bindings}
        or view.fixture_provenance is not None
    ):
        raise missing()
    require_ready(recording, now)
    row = connection.execute(
        "SELECT u.binding_json FROM recording_processing_jobs j JOIN recording_uploads u USING(upload_id) "
        "LEFT JOIN recording_test_capture_permits p ON p.permit_id=u.permit_id "
        "WHERE j.recording_id=? AND j.status='succeeded' AND u.state='ready' "
        "AND (u.permit_id IS NULL OR (p.permit_id IS NOT NULL AND p.revoked_at IS NULL))",
        (str(identifier),),
    ).fetchone()
    if row is None:
        raise ProductError(403, "GRANT_DENIED", "录音的原上传授权当前不可用。")
    original = UploadBinding.model_validate_json(row[0])
    if authority.model_copy(update={"session_id": original.session_id}) != original:
        raise ProductError(403, "GRANT_DENIED", "录音和批次的授权范围不一致。")
    if (revision is not None and view.revision != revision) or not 0 < view.byte_size <= pcm_size(
        duration_limit(view.purpose)
    ):
        raise ProductError(409, "QUALITY_INPUT_UNAVAILABLE", "录音已变化，请重新提交。")
    return recording
