import hashlib
import os
import sqlite3
from datetime import UTC, datetime
from uuid import UUID, uuid4

from shenban.product.access import ProductAccess
from shenban.product.audit_schema import AuditDiff
from shenban.product.errors import ProductError
from shenban.product.grants.ownership import GrantOwner, owner_scope
from shenban.product.identity.models import ActiveSession, Role
from shenban.product.recording_uploads.authority import denied
from shenban.product.recording_uploads.models import (
    DeleteRecording,
    DeletionAccepted,
    RecordingDeletionInput,
    RecordingDeletionJob,
)
from shenban.product.recording_uploads.schema import transaction
from shenban.product.recording_uploads.service import key_digest, mismatch
from shenban.product.recordings.files import PrivateAudio, open_audio, storage_root
from shenban.product.recordings.models import RecordingRecord
from shenban.product.recordings.repository import load_recording
from shenban.product.recovery.ledger import deletion_transaction, remember_recording


def child_owner(connection: sqlite3.Connection, access: ProductAccess, actor_id: str, child_id: str) -> GrantOwner:
    now = access.clock()
    identity = access.identities.identity(connection, actor_id, now=now)
    if Role.CHILD in identity.roles:
        raise denied()
    scope = owner_scope(connection, access.settings, identity, child_id, now)
    provider = identity.identity_provider
    if (scope.data_origin == "synthetic") != (provider == "local_research"):
        raise denied()
    if scope.data_origin == "real":
        verified = identity.verified_at
        if (
            provider == "child_workspace"
            or not provider.strip()
            or not identity.identity_subject.strip()
            or verified is None
            or verified.utcoffset() is None
            or verified > now
        ):
            raise denied()
    return scope


def owner(connection: sqlite3.Connection, access: ProductAccess, actor_id: str, record: RecordingRecord) -> GrantOwner:
    value = child_owner(connection, access, actor_id, record.view.child_id)
    if value.data_origin != record.view.data_origin:
        raise denied()
    return value


def require_job_owner(row: sqlite3.Row, scope: GrantOwner) -> None:
    if (scope.relationship_id, scope.relationship_revision) != (row["owner_relationship_id"], row["owner_revision"]):
        raise denied()


def require_unreferenced(connection: sqlite3.Connection, identifier: str) -> None:
    refs = connection.execute(
        """SELECT m.name,f."from" FROM sqlite_master m,pragma_foreign_key_list(m.name) f
        WHERE m.type='table' AND f."table"='product_recordings'
        AND m.name NOT IN ('product_recording_stage_operations','recording_file_cleanup','recording_deletion_jobs')"""
    ).fetchall()
    for table, column in refs:
        safe_table, safe_column = table.replace('"', '""'), column.replace('"', '""')
        if connection.execute(
            f'SELECT 1 FROM "{safe_table}" WHERE "{safe_column}"=? LIMIT 1', (identifier,)
        ).fetchone():
            raise ProductError(409, "RECORDING_IN_USE", "录音仍有下游资料关联，请先核对关联和删除影响")


def request_deletion(
    access: ProductAccess,
    session: ActiveSession,
    identifier: str,
    body: DeleteRecording,
    key: str | None,
    request_id: str,
) -> DeletionAccepted:
    operation = key_digest(key)
    digest = hashlib.sha256((identifier + "/" + body.model_dump_json()).encode()).hexdigest()
    with deletion_transaction(access.settings) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA secure_delete=ON")
        now = access.clock()
        identity = access.identities.current_identity(connection, session, now)
        restored = connection.execute(
            "SELECT * FROM recording_replayed_deletions WHERE actor_id=? AND operation_key=?",
            (identity.user_id, operation),
        ).fetchone()
        if restored is not None:
            scope = child_owner(connection, access, identity.user_id, restored["child_id"])
            require_job_owner(restored, scope)
            if (restored["recording_id"], restored["request_digest"]) != (identifier, digest):
                raise mismatch()
            return DeletionAccepted(deletion_job_id=restored["job_id"])
        record = load_recording(connection, identifier)
        scope = owner(connection, access, identity.user_id, record)
        previous = connection.execute(
            "SELECT job_id,request_digest FROM recording_deletion_jobs WHERE actor_id=? AND operation_key=?",
            (identity.user_id, operation),
        ).fetchone()
        if previous is not None:
            if previous["request_digest"] != digest:
                raise mismatch()
            return DeletionAccepted(deletion_job_id=previous["job_id"])
        if record.view.revision != body.expected_revision or record.view.status != "ready":
            raise ProductError(
                409, "REVISION_CONFLICT", "录音版本或状态已变化，请重新读取", current_revision=record.view.revision
            )
        require_unreferenced(connection, identifier)
        job = str(uuid4())
        snapshot = RecordingDeletionInput(
            recording_id=identifier,
            purpose=record.view.purpose,
            consent_ids=record.view.consent_ids,
            recording_revision=record.view.revision,
        )
        connection.execute(
            "INSERT INTO recording_deletion_jobs VALUES (?,?,?,?,?,?,?,?,?,?,'queued',NULL,1,?,?)",
            (
                job,
                identifier,
                identity.user_id,
                scope.child_id,
                scope.relationship_id,
                scope.relationship_revision,
                snapshot.model_dump_json(),
                operation,
                digest,
                body.reason,
                now.timestamp(),
                now.timestamp(),
            ),
        )
        connection.execute(
            "UPDATE product_recordings SET status='deleted',deleted_at=?,revision=revision+1 "
            "WHERE recording_id=? AND revision=?",
            (now.timestamp(), identifier, body.expected_revision),
        )
        diff = AuditDiff(fields=("status", "deletionJobId"), revision=body.expected_revision + 1).model_dump_json(
            by_alias=True
        )
        connection.execute(
            "INSERT INTO product_audit_events "
            "(audit_id,actor_id,child_id,resource_type,resource_id,action,diff,purpose,request_id,server_time,result) "
            "VALUES (?,?,?,'recording',?,'recording.deletion_requested',?,?,?,?, 'success')",
            (
                str(uuid4()),
                identity.user_id,
                scope.child_id,
                identifier,
                diff,
                record.view.purpose,
                request_id,
                now.timestamp(),
            ),
        )
        connection.execute(
            "INSERT INTO product_outbox (event_id,event_type,resource_id,child_id,resource_version,"
            "occurred_at,payload_json) VALUES (?,'recording.deletion_requested',?,?,?,?,?)",
            (str(uuid4()), identifier, scope.child_id, body.expected_revision + 1, now.timestamp(), diff),
        )
        remember_recording(connection, job)
        return DeletionAccepted(deletion_job_id=job)


def unlink_record(access: ProductAccess, record: RecordingRecord) -> None:
    if record.view.status != "deleted":
        raise denied()
    try:
        audio = open_audio(storage_root(access.settings) / f"{record.view.recording_id}.wav")
    except FileNotFoundError:
        return
    try:
        audio.validate(record)
        remove_private(audio)
    finally:
        audio.close()


def remove_private(audio: PrivateAudio) -> None:
    audio.discard()
    try:
        os.stat(audio.name, dir_fd=audio.directory, follow_symlinks=False)
    except FileNotFoundError:
        os.fsync(audio.directory)
        return
    raise ProductError(503, "MEDIA_STORAGE_UNAVAILABLE", "原录音文件仍然存在，未确认处置完成")


def unlink_unpublished(access: ProductAccess, identifier: str) -> None:
    try:
        filename = f"{UUID(identifier)}.wav"
        audio = open_audio(storage_root(access.settings) / filename)
    except FileNotFoundError:
        return
    except ValueError:
        raise ProductError(503, "MEDIA_STORAGE_UNAVAILABLE", "待发布录音文件标识无效") from None
    try:
        remove_private(audio)
    finally:
        audio.close()


def dispose(access: ProductAccess, identifier: str) -> None:
    with transaction(access.settings, write=True) as connection:
        row = connection.execute(
            "SELECT * FROM recording_deletion_jobs WHERE job_id=? AND status='queued'", (identifier,)
        ).fetchone()
        if row is None:
            return
        try:
            record = load_recording(connection, row["recording_id"])
            scope = owner(connection, access, row["actor_id"], record)
            require_job_owner(row, scope)
            require_unreferenced(connection, row["recording_id"])
            unlink_record(access, record)
        except (ProductError, OSError) as error:
            code = error.code if isinstance(error, ProductError) else "MEDIA_STORAGE_UNAVAILABLE"
            connection.execute(
                "UPDATE recording_deletion_jobs SET status='failed',error_code=?,revision=revision+1,"
                "updated_at=? WHERE job_id=?",
                (code, access.clock().timestamp(), identifier),
            )
            connection.execute("INSERT OR IGNORE INTO recording_file_cleanup VALUES (?)", (row["recording_id"],))
            return
        connection.execute(
            "UPDATE recording_deletion_jobs SET status='succeeded',revision=revision+1,updated_at=? WHERE job_id=?",
            (access.clock().timestamp(), identifier),
        )


def deletion_view(
    connection: sqlite3.Connection,
    access: ProductAccess,
    session: ActiveSession,
    row: sqlite3.Row,
    *,
    replayed_before_publication: bool = False,
) -> RecordingDeletionJob:
    identity = access.identities.current_identity(connection, session, access.clock())
    if identity.user_id != row["actor_id"]:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前账号可读取的录音删除任务")
    if replayed_before_publication:
        scope = child_owner(connection, access, identity.user_id, row["child_id"])
    else:
        scope = owner(connection, access, identity.user_id, load_recording(connection, row["recording_id"]))
    require_job_owner(row, scope)
    return RecordingDeletionJob(
        job_id=row["job_id"],
        child_id=scope.child_id,
        created_by=identity.user_id,
        input_snapshot=RecordingDeletionInput.model_validate_json(row["input_json"]),
        status=row["status"],
        error_code=row["error_code"],
        result_ref=row["recording_id"] if row["status"] == "succeeded" else None,
        created_at=datetime.fromtimestamp(row["created_at"], UTC),
        updated_at=datetime.fromtimestamp(row["updated_at"], UTC),
        revision=row["revision"],
    )
