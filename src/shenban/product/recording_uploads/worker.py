import os
import sqlite3
from dataclasses import dataclass
from uuid import uuid4

from pydantic import TypeAdapter

from shenban.product.access import ProductAccess
from shenban.product.assessment_scales.catalog import AssessmentScales
from shenban.product.audit_schema import AuditDiff
from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError
from shenban.product.recording_uploads import assessment, scanner
from shenban.product.recording_uploads.authority import verify_worker, worker_identity
from shenban.product.recording_uploads.codec import DecodedWave, decode
from shenban.product.recording_uploads.models import ReserveUpload, UploadBinding
from shenban.product.recording_uploads.schema import transaction
from shenban.product.recording_uploads.service import policy_for_row
from shenban.product.recordings.files import PrivateAudio, open_audio, storage_root


@dataclass(frozen=True)
class Claim:
    upload_id: str
    recording_id: str
    lease_id: str
    request: ReserveUpload


def claim(access: ProductAccess, job_id: str) -> Claim | None:
    with transaction(access.settings, write=True) as connection:
        now = access.clock().timestamp()
        lease = str(uuid4())
        changed = connection.execute(
            "UPDATE recording_processing_jobs SET status='running',lease_id=?,lease_until=?,"
            "updated_at=?,revision=revision+1 WHERE job_id=? AND (status='queued' OR "
            "(status='running' AND lease_until<=?))",
            (lease, now + 60, now, job_id, now),
        )
        if not changed.rowcount:
            return None
        row = connection.execute(
            "SELECT j.recording_id,j.upload_id,u.request_json FROM recording_processing_jobs j "
            "JOIN recording_uploads u USING(upload_id) WHERE j.job_id=?",
            (job_id,),
        ).fetchone()
        return Claim(
            row["upload_id"], row["recording_id"], lease, ReserveUpload.model_validate_json(row["request_json"])
        )


def authorized(
    connection: sqlite3.Connection, access: ProductAccess, work: Claim, scales: AssessmentScales | None
) -> sqlite3.Row:
    row: sqlite3.Row | None = connection.execute(
        "SELECT u.* FROM recording_uploads u JOIN recording_processing_jobs j USING(upload_id) "
        "WHERE u.upload_id=? AND u.state='queued' AND j.status='running' AND j.lease_id=?",
        (work.upload_id, work.lease_id),
    ).fetchone()
    if row is None:
        raise ProductError(409, "STATE_TRANSITION_INVALID", "本次录音处理已停止")
    now = access.clock()
    if row["expires_at"] <= now.timestamp():
        raise ProductError(410, "RESOURCE_EXPIRED", "本次录音处理已到期")
    scope = UploadBinding.model_validate_json(row["binding_json"])
    if scope.assessment is None:
        verify_worker(connection, access, scope)
    else:
        identity = worker_identity(connection, access, scope, now)
        assessment.verify_worker(connection, access, identity, scope, scales)
    policy_for_row(connection, row, now)
    return row


def write_private(settings: ProductSettings, recording_id: str, payload: bytes) -> PrivateAudio:
    path = storage_root(settings) / f"{recording_id}.wav"
    try:
        audio = open_audio(path, create=True, create_directory=True)
    except FileExistsError:
        audio = open_audio(path)
        try:
            if audio.validate().st_size != len(payload) or os.pread(audio.descriptor, len(payload), 0) != payload:
                raise ProductError(503, "MEDIA_STORAGE_UNAVAILABLE", "录音文件无法完整核对")
            return audio
        except BaseException:
            audio.close()
            raise
    try:
        with os.fdopen(os.dup(audio.descriptor), "wb") as stream:
            stream.write(payload)
        os.fsync(audio.descriptor)
        os.fsync(audio.directory)
        audio.validate()
        return audio
    except BaseException:
        try:
            audio.discard()
        finally:
            audio.close()
        raise


def publish(
    access: ProductAccess,
    work: Claim,
    payload: bytes,
    measured: DecodedWave,
    job_id: str,
    scales: AssessmentScales | None,
) -> None:
    audio = None
    try:
        with transaction(access.settings, write=True) as connection:
            row = authorized(connection, access, work, scales)
            scope = UploadBinding.model_validate_json(row["binding_json"])
            reference = scope.assessment.reference if scope.assessment is not None else None
            audio = write_private(access.settings, work.recording_id, payload)
            info = audio.validate()
            now = access.clock().timestamp()
            authorized(connection, access, work, scales)
            ids = tuple(sorted(item.consent_id for item in scope.consent_bindings))
            connection.execute(
                "INSERT INTO product_recordings "
                "(recording_id,child_id,actor_id,consent_ids_json,purpose,mime,byte_size,duration_ms,sample_rate,"
                "channels,sha256,retention_until,status,revision,data_origin,fixture_provenance,"
                "file_device,file_inode,file_modified_ns,created_at,assessment_id) "
                "VALUES (?,?,?,?,?,'audio/wav',?,?,16000,1,?,?,'ready',1,?,NULL,?,?,?,?,?)",
                (
                    work.recording_id,
                    scope.child_id,
                    scope.actor_id,
                    TypeAdapter(tuple[str, ...]).dump_json(ids).decode(),
                    scope.purpose,
                    measured.byte_size,
                    measured.duration_ms,
                    measured.sha256,
                    row["retention_until"],
                    scope.data_origin,
                    info.st_dev,
                    info.st_ino,
                    info.st_mtime_ns,
                    now,
                    str(reference.assessment_id) if reference is not None else None,
                ),
            )
            connection.execute(
                "UPDATE recording_processing_jobs SET status='succeeded',lease_id=NULL,lease_until=NULL,"
                "revision=revision+1,updated_at=? WHERE job_id=?",
                (now, job_id),
            )
            connection.execute("UPDATE recording_uploads SET state='ready' WHERE upload_id=?", (work.upload_id,))
            connection.execute("DELETE FROM recording_upload_objects WHERE upload_id=?", (work.upload_id,))
            diff = AuditDiff(fields=("status", "byteSize", "durationMs", "purpose"), revision=1).model_dump_json(
                by_alias=True
            )
            connection.execute(
                "INSERT INTO product_audit_events "
                "(audit_id,actor_id,org_id,child_id,resource_type,resource_id,action,diff,purpose,"
                "request_id,server_time,result) "
                "VALUES (?,?,?,?,'recording',?,'recording.created',?,?,?,?,'success')",
                (
                    str(uuid4()),
                    scope.actor_id,
                    str(reference.org_id) if reference is not None else None,
                    scope.child_id,
                    work.recording_id,
                    diff,
                    scope.purpose,
                    job_id,
                    now,
                ),
            )
            connection.execute(
                "INSERT INTO product_outbox (event_id,event_type,resource_id,child_id,resource_version,"
                "occurred_at,payload_json) VALUES (?,'recording.created',?,?,1,?,?)",
                (str(uuid4()), work.recording_id, scope.child_id, now, diff),
            )
            connection.execute("DELETE FROM recording_publish_intents WHERE recording_id=?", (work.recording_id,))
    finally:
        if audio is not None:
            audio.close()


def process(access: ProductAccess, job_id: str, scales: AssessmentScales | None = None) -> None:
    work = claim(access, job_id)
    if work is None:
        return
    try:
        with transaction(access.settings) as connection:
            authorized(connection, access, work, scales)
            row = connection.execute(
                "SELECT payload FROM recording_upload_objects WHERE upload_id=?", (work.upload_id,)
            ).fetchone()
            if row is None:
                raise ProductError(409, "UPLOAD_CONTENT_MISSING", "录音上传内容已不可用")
            payload = bytes(row[0])
        measured = decode(payload, work.request)
        scanner.scan(payload)
        publish(access, work, payload, measured, job_id, scales)
        return
    except ProductError as error:
        code = error.code
    except (OSError, sqlite3.Error, ValueError):
        code = "MEDIA_STORAGE_UNAVAILABLE"
    with transaction(access.settings, write=True) as connection:
        changed = connection.execute(
            "UPDATE recording_processing_jobs SET status='failed',error_code=?,updated_at=?,"
            "revision=revision+1,lease_id=NULL,lease_until=NULL WHERE job_id=? AND status='running' AND lease_id=?",
            (code, access.clock().timestamp(), job_id, work.lease_id),
        )
        if changed.rowcount:
            connection.execute("DELETE FROM recording_upload_objects WHERE upload_id=?", (work.upload_id,))
            connection.execute("UPDATE recording_uploads SET state='failed' WHERE upload_id=?", (work.upload_id,))
