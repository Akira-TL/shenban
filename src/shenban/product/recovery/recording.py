import sqlite3
from datetime import datetime
from uuid import uuid4

from shenban.product.access import ProductAccess
from shenban.product.audit_schema import AuditDiff
from shenban.product.database import connect
from shenban.product.recording_uploads.deletion import require_unreferenced, unlink_record, unlink_unpublished
from shenban.product.recording_uploads.models import UploadBinding
from shenban.product.recordings.files import storage_root
from shenban.product.recordings.models import RecordingRecord
from shenban.product.recordings.repository import load_recording
from shenban.product.recovery.events import RecordingErasure, RecordingTarget
from shenban.product.recovery.ledger import RecoveryError
from shenban.product.recovery.targets import require_scope


def file_exists(access: ProductAccess, identifier: str) -> bool:
    try:
        (storage_root(access.settings) / f"{identifier}.wav").lstat()
    except FileNotFoundError:
        return False
    return True


def stop_upload(
    connection: sqlite3.Connection, access: ProductAccess, entry: RecordingErasure, *, has_recording: bool
) -> None:
    recording = str(entry.target.recording_id)
    upload = entry.upload
    source = connection.execute(
        "SELECT upload_id FROM recording_processing_jobs WHERE recording_id=?", (recording,)
    ).fetchone()
    if source is not None and (upload is None or source[0] != str(upload.upload_id)):
        raise RecoveryError("恢复副本中的录音发布来源与删除清单不一致")
    if upload is None:
        return
    identifier = str(upload.upload_id)
    row = connection.execute(
        "SELECT u.child_id,u.binding_json,u.state,j.job_id,j.recording_id,j.status FROM recording_uploads u "
        "LEFT JOIN recording_processing_jobs j USING(upload_id) WHERE u.upload_id=?",
        (identifier,),
    ).fetchone()
    if row is None:
        return
    child, payload, state, job, linked_recording, status = row
    binding = UploadBinding.model_validate_json(payload)
    if (
        child != str(entry.child_id)
        or binding.child_id != child
        or binding.family_id != str(entry.owner.family_id)
        or binding.purpose != entry.target.purpose
        or {item.consent_id for item in binding.consent_bindings} != set(map(str, entry.target.consent_ids))
        or (job is not None and (job, linked_recording) != (str(upload.processing_id), recording))
    ):
        raise RecoveryError("恢复副本中的待发布录音归属与删除清单不一致")
    if not has_recording and (state == "ready" or status == "succeeded"):
        raise RecoveryError("恢复副本缺少已发布录音的登记")
    if not has_recording and file_exists(access, recording):
        intent = connection.execute(
            "SELECT 1 FROM recording_publish_intents WHERE recording_id=?", (recording,)
        ).fetchone()
        if job is None or intent is None:
            raise RecoveryError("恢复副本中留有无法核对归属的录音文件")
        unlink_unpublished(access, recording)
    connection.execute(
        "UPDATE recording_uploads SET state='cancelled' WHERE upload_id=? "
        "AND state IN ('reserved','uploaded','queued')",
        (identifier,),
    )
    connection.execute(
        "UPDATE recording_processing_jobs SET status='cancelled',lease_id=NULL,lease_until=NULL,"
        "error_code='RECORDING_DELETION_REQUESTED',revision=revision+1,updated_at=? "
        "WHERE upload_id=? AND status IN ('queued','running')",
        (access.clock().timestamp(), identifier),
    )
    connection.execute("DELETE FROM recording_upload_objects WHERE upload_id=?", (identifier,))
    connection.execute("DELETE FROM recording_publish_intents WHERE recording_id=?", (recording,))


def require_matching_receipt(connection: sqlite3.Connection, table: str, entry: RecordingErasure) -> bool:
    row = connection.execute(
        "SELECT recording_id,child_id,actor_id,owner_relationship_id,owner_revision,operation_key,request_digest,"
        f"input_json FROM {table} WHERE job_id=?",
        (str(entry.job_id),),
    ).fetchone()
    if row is None:
        return False
    if row[:7] != receipt_scope(entry) or RecordingTarget.model_validate_json(row[7]) != entry.target:
        raise RecoveryError("恢复副本中的单条录音回执与删除清单不一致")
    return True


def receipt_scope(entry: RecordingErasure) -> tuple[str, str, str, str, int, str, str]:
    return (
        str(entry.target.recording_id),
        str(entry.child_id),
        str(entry.owner.actor_id),
        str(entry.owner.relationship_id),
        entry.owner.relationship_revision,
        entry.operation_key,
        entry.request_digest,
    )


def restore_published(
    connection: sqlite3.Connection,
    access: ProductAccess,
    entry: RecordingErasure,
    record: RecordingRecord,
    now: datetime,
) -> bool:
    identifier, child = str(entry.target.recording_id), str(entry.child_id)
    target, view = entry.target, record.view
    if (
        view.child_id != child
        or view.data_origin != "synthetic"
        or view.purpose != target.purpose
        or set(view.consent_ids) != set(map(str, target.consent_ids))
        or view.revision - int(view.status == "deleted") > target.recording_revision
    ):
        raise RecoveryError("恢复副本中的已发布录音归属与删除清单不一致")
    job = str(entry.job_id)
    exists = require_matching_receipt(connection, "recording_deletion_jobs", entry)
    if require_matching_receipt(connection, "recording_replayed_deletions", entry):
        raise RecoveryError("已取消发布的录音重新出现")
    require_unreferenced(connection, identifier)
    stop_upload(connection, access, entry, has_recording=True)
    if view.status == "ready":
        connection.execute(
            "UPDATE product_recordings SET status='deleted',deleted_at=?,revision=revision+1 WHERE recording_id=?",
            (now.timestamp(), identifier),
        )
        record = load_recording(connection, identifier)
    unlink_record(access, record)
    connection.execute("DELETE FROM recording_file_cleanup WHERE recording_id=?", (identifier,))

    if exists:
        updated = connection.execute(
            "UPDATE recording_deletion_jobs SET status='succeeded',error_code=NULL,revision=revision+1,updated_at=? "
            "WHERE job_id=? AND status!='succeeded'",
            (now.timestamp(), job),
        )
        return updated.rowcount == 1
    connection.execute(
        "INSERT INTO recording_deletion_jobs (job_id,recording_id,child_id,actor_id,owner_relationship_id,"
        "owner_revision,operation_key,request_digest,input_json,reason,status,error_code,revision,"
        "created_at,updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,'','succeeded',NULL,2,?,?)",
        (job, *receipt_scope(entry), target.model_dump_json(), entry.created_at.timestamp(), now.timestamp()),
    )
    return True


def restore_unpublished(
    connection: sqlite3.Connection, access: ProductAccess, entry: RecordingErasure, now: datetime
) -> bool:
    exists = require_matching_receipt(connection, "recording_replayed_deletions", entry)
    stop_upload(connection, access, entry, has_recording=False)
    if file_exists(access, str(entry.target.recording_id)):
        raise RecoveryError("恢复副本中留有无法核对归属的录音文件")
    if exists:
        return False
    connection.execute(
        "INSERT INTO recording_replayed_deletions (job_id,recording_id,child_id,actor_id,owner_relationship_id,"
        "owner_revision,operation_key,request_digest,input_json,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            str(entry.job_id),
            *receipt_scope(entry),
            entry.target.model_dump_json(),
            entry.created_at.timestamp(),
            now.timestamp(),
        ),
    )
    return True


def restore_recording(access: ProductAccess, entry: RecordingErasure) -> None:
    identifier = str(entry.target.recording_id)
    now = access.clock()
    with connect(access.settings) as connection:
        connection.execute("PRAGMA secure_delete=ON")
        connection.execute("BEGIN IMMEDIATE")
        if not require_scope(connection, entry.child_id, entry.owner.family_id):
            if file_exists(access, identifier):
                raise RecoveryError("恢复副本中留有无法核对归属的录音文件")
            return
        found = connection.execute("SELECT 1 FROM product_recordings WHERE recording_id=?", (identifier,)).fetchone()
        if found is None:
            changed = restore_unpublished(connection, access, entry, now)
        else:
            changed = restore_published(connection, access, entry, load_recording(connection, identifier), now)
        if changed:
            diff = AuditDiff(fields=("status", "deletionJobId"), revision=entry.target.recording_revision + 1)
            connection.execute(
                "INSERT INTO product_audit_events "
                "(audit_id,actor_id,child_id,resource_type,resource_id,action,diff,purpose,request_id,"
                "server_time,result) "
                "VALUES (?,?,?,'recording',?,'recording.erasure_replayed',?,?,?,?, 'success')",
                (
                    str(uuid4()),
                    str(entry.owner.actor_id),
                    str(entry.child_id),
                    identifier,
                    diff.model_dump_json(by_alias=True),
                    entry.target.purpose,
                    str(uuid4()),
                    now.timestamp(),
                ),
            )
