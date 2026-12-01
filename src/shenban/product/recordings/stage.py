import sqlite3
from datetime import datetime, timedelta
from uuid import uuid4

from pydantic import TypeAdapter

from shenban.product.audit_schema import AuditDiff
from shenban.product.database import Clock, ProductSettings, connect, utc_now
from shenban.product.errors import ProductError
from shenban.product.grants.access import ChildResource, GrantAccess, GrantPermit
from shenban.product.grants.ownership import owner_scope
from shenban.product.identity.store import secret_digest
from shenban.product.recordings.files import open_audio, open_recording, storage_root
from shenban.product.recordings.models import RecordingView, SyntheticRecordingInput
from shenban.product.recordings.repository import initialize_recordings, load_recording, require_ready
from shenban.product.recordings.wave_fixture import normalize_wave


def stage_authority(
    connection: sqlite3.Connection,
    gate: GrantAccess,
    request: SyntheticRecordingInput,
    recording_id: str,
    now: datetime,
) -> GrantPermit:
    identity = gate.identities.identity(connection, str(request.actor_id), now=now)
    if identity.identity_provider != "local_research":
        raise gate.denied()
    owner = owner_scope(connection, gate.settings, identity, str(request.child_id), now)
    if owner.data_origin != "synthetic":
        raise gate.denied()
    if not now < request.retention_until <= now + timedelta(hours=24):
        raise ProductError(422, "VALIDATION_FAILED", "请显式指定未来24小时内的非永久测试保留期限")
    return gate.for_identity(
        connection,
        identity,
        ChildResource(recording_id, str(request.child_id), "synthetic", True),
        "audio.read",
        request.purpose,
        None,
    )


def cached_recording(
    connection: sqlite3.Connection, settings: ProductSettings, request: SyntheticRecordingInput, now: datetime
) -> RecordingView | None:
    row = connection.execute(
        "SELECT request_digest, recording_id FROM product_recording_stage_operations "
        "WHERE actor_id = ? AND operation_id = ?",
        (str(request.actor_id), str(request.operation_id)),
    ).fetchone()
    if row is None:
        return None
    if row[0] != secret_digest(request.model_dump_json(by_alias=True)):
        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "原登记操作标识已用于不同的录音准备内容")
    record = load_recording(connection, str(row[1]))
    require_ready(record, now)
    opened = open_recording(settings, record)
    opened.close()
    return record.view


def stage_synthetic_recording(
    settings: ProductSettings, request: SyntheticRecordingInput, *, clock: Clock = utc_now
) -> RecordingView:
    request = SyntheticRecordingInput.model_validate_json(request.model_dump_json())
    if not settings.allow_synthetic_data:
        raise ProductError(403, "GRANT_DENIED", "必须显式启用合成资料测试模式")
    gate = GrantAccess(settings, clock)
    initialize_recordings(settings)
    recording_id = str(uuid4())
    with connect(settings) as connection:
        connection.execute("BEGIN")
        snapshot = stage_authority(connection, gate, request, recording_id, clock())
        cached = cached_recording(connection, settings, request, clock())
        if cached is not None:
            return cached
    try:
        source = open_audio(request.input_path)
    except (OSError, ValueError):
        raise ProductError(422, "VALIDATION_FAILED", "合成录音输入文件必须存在、私有且不能使用符号链接") from None
    try:
        candidate = open_audio(storage_root(settings) / f"{recording_id}.wav", create=True, create_directory=True)
    except (OSError, ValueError):
        source.close()
        raise ProductError(503, "SERVICE_UNAVAILABLE", "私有录音存储当前不可用") from None
    except BaseException:
        source.close()
        raise
    committed = False
    try:
        duration, byte_size, fingerprint = normalize_wave(source, candidate)
        info = candidate.validate()
        with connect(settings) as connection:
            connection.execute("BEGIN IMMEDIATE")
            now = clock()
            current = stage_authority(connection, gate, request, recording_id, now)
            if current != snapshot:
                raise gate.denied()
            cached = cached_recording(connection, settings, request, now)
            if cached is not None:
                return cached
            consents = tuple(sorted(item.consent_id for item in current.consent_bindings))
            connection.execute(
                "INSERT INTO product_recordings "
                "(recording_id, child_id, actor_id, consent_ids_json, purpose, mime, byte_size, duration_ms, "
                "sample_rate, channels, sha256, retention_until, status, revision, data_origin, fixture_provenance, "
                "file_device, file_inode, file_modified_ns, created_at) "
                "VALUES (?, ?, ?, ?, ?, 'audio/wav', ?, ?, 16000, 1, ?, ?, 'ready', 1, 'synthetic', "
                "'synthetic-square-wave-400hz-v1', ?, ?, ?, ?)",
                (
                    recording_id,
                    str(request.child_id),
                    str(request.actor_id),
                    TypeAdapter(tuple[str, ...]).dump_json(consents).decode(),
                    request.purpose,
                    byte_size,
                    duration,
                    fingerprint,
                    request.retention_until.timestamp(),
                    info.st_dev,
                    info.st_ino,
                    info.st_mtime_ns,
                    now.timestamp(),
                ),
            )
            connection.execute(
                "INSERT INTO product_recording_stage_operations VALUES (?, ?, ?, ?)",
                (
                    str(request.actor_id),
                    str(request.operation_id),
                    secret_digest(request.model_dump_json(by_alias=True)),
                    recording_id,
                ),
            )
            connection.execute(
                "INSERT INTO product_audit_events "
                "(audit_id, actor_id, org_id, child_id, resource_type, resource_id, action, diff, purpose, "
                "request_id, server_time, result) VALUES (?, ?, NULL, ?, 'recording', ?, "
                "'recording.synthetic_staged', ?, ?, ?, ?, 'success')",
                (
                    str(uuid4()),
                    str(request.actor_id),
                    str(request.child_id),
                    recording_id,
                    AuditDiff(
                        fields=("status", "purpose", "byteSize", "retentionUntil", "dataOrigin"), revision=1
                    ).model_dump_json(by_alias=True),
                    request.purpose,
                    str(request.operation_id),
                    now.timestamp(),
                ),
            )
            view = load_recording(connection, recording_id).view
        committed = True
        return view
    except sqlite3.Error:
        raise ProductError(
            503, "SERVICE_UNAVAILABLE", "录音登记未完成，请使用原操作标识查询或重试", retryable=True
        ) from None
    except OSError:
        raise ProductError(503, "SERVICE_UNAVAILABLE", "私有录音文件处理未完成") from None
    finally:
        source.close()
        try:
            if not committed:
                candidate.discard()
        finally:
            candidate.close()
