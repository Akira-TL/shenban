import json
import sqlite3
from datetime import datetime
from uuid import UUID

from shenban.product.deletion_requests import adaptations, targets, whole_child
from shenban.product.devices.media.erasure import cancel_reserved_playbacks
from shenban.product.expression_exports.repository import invalidate_deletion_exports
from shenban.product.recovery.events import AcceptedErasure
from shenban.product.recovery.ledger import RecoveryError


def ids(values: tuple[UUID, ...]) -> str:
    return json.dumps(tuple(map(str, values)))


def require_scope(connection: sqlite3.Connection, child: UUID, family: UUID) -> bool:
    row = connection.execute(
        "SELECT owner_family_id,data_origin FROM product_children WHERE child_id=?", (str(child),)
    ).fetchone()
    if row is None:
        return False
    if row != (str(family), "synthetic"):
        raise RecoveryError("旧快照里的儿童归属与受理时不一致")
    return True


def restore_expressions(connection: sqlite3.Connection, event: AcceptedErasure) -> None:
    child = str(event.scope.child_id)
    family = str(event.owner.family_id)
    job = str(event.job_id)
    requested = {
        str(target.session_id): str(target.record_id) if target.record_id else None
        for target in event.targets.expressions
    }
    recordings = ids(event.targets.recordings)
    rows = connection.execute(
        "SELECT s.session_id,s.child_id,s.family_id,s.actor_id,s.operation_id,r.record_id,r.child_id "
        "FROM product_expression_sessions s LEFT JOIN product_expression_records r USING(session_id) "
        "WHERE s.session_id IN (SELECT value FROM json_each(?)) "
        "OR s.session_id IN (SELECT session_id FROM product_expression_recording_sources "
        "WHERE recording_id IN (SELECT value FROM json_each(?))) "
        "OR r.recording_id IN (SELECT value FROM json_each(?))",
        (json.dumps(tuple(requested)), recordings, recordings),
    )
    for session, owner, owner_family, actor, operation, record, record_child in rows:
        expected = requested.get(session)
        if owner != child or owner_family != family or (record is not None and record_child != child):
            raise RecoveryError("恢复中的表达资料归属与清单不一致")
        if expected is not None and record is not None and expected != record:
            raise RecoveryError("恢复中的表达记录编号与清单不一致")
        connection.execute(
            "INSERT INTO product_data_deletion_expressions(session_id,record_id,actor_id,operation_id,job_id) "
            "VALUES (?,?,?,?,?)",
            (session, record, actor, operation, job),
        )


def restore_audio(connection: sqlite3.Connection, event: AcceptedErasure) -> None:
    child, job = str(event.scope.child_id), str(event.job_id)
    for table, registry, key, requested in (
        ("product_recordings", "product_data_deletion_recordings", "recording_id", event.targets.recordings),
        ("recording_uploads", "product_data_deletion_uploads", "upload_id", event.targets.uploads),
    ):
        rows = connection.execute(
            f"SELECT {key},child_id FROM {table} WHERE {key} IN (SELECT value FROM json_each(?))", (ids(requested),)
        )
        for identifier, owner in rows:
            if owner != child:
                raise RecoveryError("恢复中的录音或上传归属与清单不一致")
            connection.execute(f"INSERT INTO {registry}({key},job_id) VALUES (?,?)", (identifier, job))


def restore_models(connection: sqlite3.Connection, event: AcceptedErasure) -> None:
    child, job = str(event.scope.child_id), str(event.job_id)
    recordings = ids(event.targets.recordings)
    samples = connection.execute(
        "SELECT sample_id,child_id,collection_id,attempt_id FROM product_collection_samples "
        "WHERE sample_id IN (SELECT value FROM json_each(?)) OR recording_id IN (SELECT value FROM json_each(?))",
        (ids(event.targets.samples), recordings),
    )
    for sample, owner, collection, attempt in samples:
        if owner != child:
            raise RecoveryError("恢复中的样本归属与清单不一致")
        connection.execute(
            "INSERT INTO product_data_deletion_samples(sample_id,job_id,collection_id,attempt_id) VALUES (?,?,?,?)",
            (sample, job, collection, attempt),
        )
    models = connection.execute(
        "SELECT j.job_id,j.child_id,c.profile_id,c.child_id FROM product_adaptation_jobs j "
        "LEFT JOIN product_recognition_candidates c USING(job_id) "
        "WHERE j.job_id IN (SELECT value FROM json_each(?)) OR EXISTS ("
        "SELECT 1 FROM json_each(j.snapshot_json,'$.samples') sample WHERE "
        "json_extract(sample.value,'$.audio.recording_id') IN (SELECT value FROM json_each(?)))",
        (ids(event.targets.adaptations), recordings),
    )
    for model, owner, profile, profile_owner in models:
        if owner != child or (profile is not None and profile_owner != child):
            raise RecoveryError("恢复中的个人模型归属与清单不一致")
        connection.execute(
            "INSERT INTO product_data_deletion_adaptations(adaptation_id,job_id,profile_id) VALUES (?,?,?)",
            (model, job, profile),
        )


def register(connection: sqlite3.Connection, event: AcceptedErasure, now: datetime) -> None:
    scope, owner = event.scope, event.owner
    child, job = str(scope.child_id), str(event.job_id)
    actor = connection.execute(
        "SELECT identity_provider,identity_subject FROM identity_users WHERE user_id=?", (str(owner.actor_id),)
    ).fetchone()
    if actor is None:
        raise RecoveryError("旧备份缺少原申请人的业务标识")
    connection.execute(
        "INSERT INTO product_data_deletion_jobs (job_id,child_id,actor_id,identity_provider,identity_subject,"
        "relationship_id,relationship_revision,operation_id,request_digest,scope_json,impact_json,status,revision,"
        "created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,'queued',1,?,?)",
        (
            job,
            child,
            str(owner.actor_id),
            *actor,
            str(owner.relationship_id),
            owner.relationship_revision,
            str(event.operation_id),
            event.request_digest,
            scope.model_dump_json(),
            event.impact.model_dump_json(),
            event.created_at.timestamp(),
            now.timestamp(),
        ),
    )
    if scope.whole_child:
        targets.register(connection, scope, job)
        adaptations.register(connection, scope, job)
        whole_child.register(
            connection,
            scope,
            job,
            now,
            device_bindings=event.targets.device_bindings,
            device_pairings=event.targets.device_pairings,
        )
    else:
        restore_expressions(connection, event)
        if scope.includes_models:
            restore_audio(connection, event)
            restore_models(connection, event)
    cancel_reserved_playbacks(connection, job)
    if scope.includes_models:
        targets.restrict_media(connection, job, child, now)
        adaptations.restrict(connection, job, child, now)
    expired = invalidate_deletion_exports(connection, scope.child_id, job, now, accepted_ids=event.targets.exports)
    connection.execute(
        "UPDATE product_data_deletion_jobs SET invalidated_exports=? WHERE job_id=?", (len(expired), job)
    )
