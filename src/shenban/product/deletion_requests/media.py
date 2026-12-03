import sqlite3
from datetime import datetime

from shenban.product.access import ProductAccess
from shenban.product.deletion_requests.models import MediaDisposition
from shenban.product.errors import ProductError
from shenban.product.grants.models import DataOrigin
from shenban.product.recording_uploads.deletion import unlink_record, unlink_unpublished
from shenban.product.recording_uploads.models import UploadBinding
from shenban.product.recordings.repository import load_recording


def disposition(connection: sqlite3.Connection, job_id: str) -> MediaDisposition:
    recordings, recordings_disposed = connection.execute(
        "SELECT count(*),count(disposed_at) FROM product_data_deletion_recordings WHERE job_id=?", (job_id,)
    ).fetchone()
    uploads, uploads_disposed = connection.execute(
        "SELECT count(*),count(disposed_at) FROM product_data_deletion_uploads WHERE job_id=?", (job_id,)
    ).fetchone()
    return MediaDisposition(
        recordings=recordings,
        recordings_disposed=recordings_disposed,
        uploads=uploads,
        uploads_disposed=uploads_disposed,
    )


def child_origin(connection: sqlite3.Connection, child_id: str) -> DataOrigin:
    row = connection.execute("SELECT data_origin FROM product_children WHERE child_id=?", (child_id,)).fetchone()
    if row is None or row[0] not in ("synthetic", "real"):
        raise ProductError(409, "DELETION_TARGET_CHANGED", "儿童资料来源暂无法核对")
    return "real" if row[0] == "real" else "synthetic"


def dispose_next(connection: sqlite3.Connection, access: ProductAccess, job_id: str, child_id: str) -> bool:
    recording = connection.execute(
        "SELECT recording_id FROM product_data_deletion_recordings WHERE job_id=? AND disposed_at IS NULL "
        "ORDER BY recording_id LIMIT 1",
        (job_id,),
    ).fetchone()
    now = access.clock().timestamp()
    if recording:
        identifier = str(recording[0])
        origin = child_origin(connection, child_id)
        item = load_recording(connection, identifier)
        if (item.view.child_id, item.view.data_origin) != (child_id, origin):
            raise ProductError(409, "DELETION_TARGET_CHANGED", "原录音与已核验的儿童范围不一致")
        unlink_record(access, item)
        connection.execute("DELETE FROM recording_file_cleanup WHERE recording_id=?", (identifier,))
        connection.execute(
            "UPDATE product_data_deletion_recordings SET disposed_at=? WHERE recording_id=?", (now, identifier)
        )
        return True
    return dispose_upload(connection, access, job_id, child_id, now)


def dispose_upload(
    connection: sqlite3.Connection, access: ProductAccess, job_id: str, child_id: str, when: float
) -> bool:
    row = connection.execute(
        "SELECT t.upload_id,u.child_id,u.actor_id,u.state,u.binding_json,i.recording_id,p.status "
        "FROM product_data_deletion_uploads t "
        "LEFT JOIN recording_uploads u USING(upload_id) LEFT JOIN recording_processing_jobs p USING(upload_id) "
        "LEFT JOIN recording_publish_intents i ON i.recording_id=p.recording_id "
        "WHERE t.job_id=? AND t.disposed_at IS NULL ORDER BY t.upload_id LIMIT 1",
        (job_id,),
    ).fetchone()
    if row is None:
        return False
    identifier, upload_child, actor_id, state, binding_json, published, processing = row
    if upload_child != child_id or state in ("reserved", "uploaded", "queued"):
        raise ProductError(409, "DELETION_TARGET_CHANGED", "上传对象与已核验的儿童范围不一致")
    origin = child_origin(connection, child_id)
    try:
        binding = UploadBinding.model_validate_json(binding_json)
    except ValueError:
        raise ProductError(409, "DELETION_TARGET_CHANGED", "无法核对上传对象的原采集绑定") from None
    if (binding.child_id, binding.actor_id, binding.data_origin) != (child_id, actor_id, origin):
        raise ProductError(409, "DELETION_TARGET_CHANGED", "暂存录音的采集来源与已核验范围不一致")
    if published:
        known = connection.execute(
            "SELECT child_id,data_origin FROM product_recordings WHERE recording_id=?", (published,)
        ).fetchone()
        if known is None:
            if processing not in ("failed", "cancelled"):
                raise ProductError(409, "DELETION_TARGET_CHANGED", "待发布录音仍有未停止的任务")
            unlink_unpublished(access, published)
        elif tuple(known) != (child_id, origin):
            raise ProductError(409, "DELETION_TARGET_CHANGED", "上传关联的录音与已核验范围不一致")
        connection.execute("DELETE FROM recording_publish_intents WHERE recording_id=?", (published,))
    connection.execute("DELETE FROM recording_upload_objects WHERE upload_id=?", (identifier,))
    connection.execute("UPDATE product_data_deletion_uploads SET disposed_at=? WHERE upload_id=?", (when, identifier))
    return True


def erase_samples(connection: sqlite3.Connection, job_id: str, child_id: str, now: datetime) -> int:
    samples = (
        "SELECT sample_id FROM product_collection_samples WHERE child_id=? AND (recording_id IN ("
        "SELECT recording_id FROM product_data_deletion_recordings WHERE job_id=?) OR sample_id IN ("
        "SELECT sample_id FROM product_data_deletion_samples WHERE job_id=?))"
    )
    connection.execute(
        "UPDATE product_collections SET revision=revision+1,updated_at=? "
        "WHERE collection_id IN (SELECT collection_id FROM product_collection_samples "
        f"WHERE sample_id IN ({samples}))",
        (now.timestamp(), child_id, job_id, job_id),
    )
    for table in (
        "product_collection_confirmed_items",
        "product_collection_sample_operations",
        "product_collection_sample_removals",
    ):
        connection.execute(f"DELETE FROM {table} WHERE sample_id IN ({samples})", (child_id, job_id, job_id))
    removed = connection.execute(
        f"DELETE FROM product_collection_samples WHERE sample_id IN ({samples})", (child_id, job_id, job_id)
    )
    return removed.rowcount
