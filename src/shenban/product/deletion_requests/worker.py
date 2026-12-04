import logging
import sqlite3
from datetime import datetime
from threading import Event
from uuid import uuid4

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.deletion_requests import adaptations, repository, voice, whole_child
from shenban.product.deletion_requests.disposal import erase_expressions
from shenban.product.deletion_requests.media import child_origin, dispose_next, disposition, erase_samples
from shenban.product.deletion_requests.models import DeletionResult, PreviewRequest
from shenban.product.devices.erasure_pairings import register_device_pairings
from shenban.product.devices.media.erasure import pending_captures, pending_playbacks
from shenban.product.devices.media.erasure_binding_worker import ErasureBindingWorker
from shenban.product.devices.media.erasure_bindings import pending_bindings, register_device_bindings
from shenban.product.errors import ProductError
from shenban.product.personal_voice import deletion as voice_erasure


def process(access: ProductAccess, identifier: str, bindings: ErasureBindingWorker | None = None) -> None:
    try:
        while True:
            voice.gateway_step(access, identifier)
            if advance(access, identifier):
                continue
            if bindings is None or not bindings.advance(identifier):
                break
    except ProductError as error:
        failed(access, identifier, error.code)
    except sqlite3.IntegrityError:
        failed(access, identifier, "DELETION_STORAGE_CONFLICT")
    except OSError:
        failed(access, identifier, "MEDIA_STORAGE_UNAVAILABLE")


def advance(access: ProductAccess, identifier: str) -> bool:
    with connect(access.settings) as connection:
        connection.execute("PRAGMA secure_delete=ON")
        connection.execute("BEGIN IMMEDIATE")
        row = repository.by_id(connection, identifier)
        if row is None or row["status"] != "queued":
            return False
        now = access.clock()
        voice.require_owner(access, connection, row, now)
        return erase_step(connection, access, row, now)


def erase_step(
    connection: sqlite3.Connection,
    access: ProductAccess,
    row: sqlite3.Row,
    now: datetime,
    *,
    restoring: bool = False,
) -> bool:
    identifier = str(row["job_id"])
    scope = PreviewRequest.model_validate_json(row["scope_json"])
    child_id = str(scope.child_id)
    if child_id != row["child_id"]:
        raise ProductError(409, "DELETION_TARGET_CHANGED", "受理回执的儿童与处置范围不一致")
    if restoring and child_origin(connection, child_id) != "synthetic":
        raise ProductError(409, "DELETION_TARGET_CHANGED", "旧快照重放仅适用于合成资料")
    if scope.whole_child:
        register_device_bindings(connection, identifier, child_id)
        register_device_pairings(connection, identifier, child_id)
    voice.prepare(connection, access.settings, row, scope, now, restoring=restoring)
    step = (
        adaptations.dispose_next(connection, access.settings, identifier, child_id, now, restoring=restoring)
        if scope.includes_models
        else "idle"
    )
    if step == "waiting":
        return False
    if (
        step == "completed"
        or (scope.includes_recordings and dispose_next(connection, access, identifier, child_id))
        or (scope.whole_child and whole_child.dispose_avatar(connection, access.settings, identifier, now))
    ):
        connection.execute(
            "UPDATE product_data_deletion_jobs SET revision=revision+1,updated_at=? WHERE job_id=?",
            (access.clock().timestamp(), identifier),
        )
        return True

    voice_status = voice_erasure.disposition(connection, identifier) if scope.includes_voices else None
    if voice_status is not None and voice_status.pending_gateway:
        return False
    if (scope.whole_child and pending_captures(connection, child_id)) or pending_playbacks(
        connection, identifier, child_id if scope.whole_child else None
    ):
        return False
    if scope.whole_child and pending_bindings(connection, identifier, child_id):
        return False
    connection.execute("UPDATE product_data_deletion_jobs SET status='running' WHERE job_id=?", (identifier,))
    expressions = erase_expressions(connection, identifier, row["invalidated_exports"])
    result = expressions
    if scope.includes_voice_samples and not scope.includes_models:
        result = result.model_copy(update={"collection_samples": erase_samples(connection, identifier, child_id, now)})
    if scope.includes_models:
        files = disposition(connection, identifier)
        adapted, versions = adaptations.erase_rows(connection, identifier, child_id)
        samples = erase_samples(connection, identifier, child_id, now)
        if scope.whole_child:
            voice_erasure.whole_child_cleanup(connection, child_id)
        erased = whole_child.erase(connection, child_id, identifier, now) if scope.whole_child else 0
        result = DeletionResult(
            expression_records=expressions.expression_records,
            expression_sessions=expressions.expression_sessions,
            expression_exports=expressions.expression_exports,
            recordings=files.recordings_disposed,
            recording_uploads=files.uploads_disposed,
            collection_samples=samples,
            adaptation_jobs=adapted,
            profile_versions=versions,
            child_profiles=erased,
        )
    if scope.voice_plan is not None and scope.voice_plan.reuse_erasure is not None:
        result = result.model_copy(
            update={"collection_samples": result.collection_samples + scope.voice_plan.reuse_erasure.removed}
        )
    if voice_status is not None:
        count = connection.execute(
            "SELECT count(*) FROM product_data_deletion_voices WHERE job_id=? "
            "AND json_extract(target_json,'$.voice_version_id') IS NOT NULL",
            (identifier,),
        ).fetchone()[0]
        result = result.model_copy(update={"voice_jobs": voice_status.jobs, "voice_profile_versions": count})
    connection.execute(
        "UPDATE product_data_deletion_jobs SET status='succeeded',revision=revision+1,"
        "result_json=?,updated_at=? WHERE job_id=?",
        (result.model_dump_json(), access.clock().timestamp(), identifier),
    )
    done = repository.by_id(connection, identifier)
    if done is None:
        raise repository.missing()
    state = "restore_succeeded" if restoring else "succeeded"
    repository.audit(connection, repository.receipt(connection, done).job, row["actor_id"], str(uuid4()), state)
    return False


def failed(access: ProductAccess, identifier: str, code: str) -> None:
    with connect(access.settings) as connection:
        connection.execute("BEGIN IMMEDIATE")
        change = connection.execute(
            "UPDATE product_data_deletion_jobs SET status='failed',error_code=?,revision=revision+1,updated_at=? "
            "WHERE job_id=? AND status='queued'",
            (code, access.clock().timestamp(), identifier),
        )
        if change.rowcount == 1:
            row = repository.by_id(connection, identifier)
            if row is None:
                raise repository.missing()
            repository.audit(
                connection, repository.receipt(connection, row).job, row["actor_id"], str(uuid4()), "failed"
            )


def maintain(access: ProductAccess, stop: Event, wake: Event, bindings: ErasureBindingWorker | None = None) -> None:
    batch_size = 16
    after: tuple[float, str] | None = None
    while not stop.is_set():
        wake.clear()
        try:
            with connect(access.settings) as connection:
                jobs = connection.execute(
                    "SELECT created_at,job_id FROM product_data_deletion_jobs WHERE status='queued' "
                    "AND (? IS NULL OR (created_at,job_id)>(?,?)) ORDER BY created_at,job_id LIMIT ?",
                    (after[0], *after, batch_size) if after else (None, None, None, batch_size),
                ).fetchall()
            after = jobs[-1] if len(jobs) == batch_size else None
            for _, identifier in jobs:
                if stop.is_set():
                    return
                process(access, str(identifier), bindings)
        except (OSError, sqlite3.Error, ProductError):
            logging.getLogger(__name__).warning("资料删除队列暂不可执行，将再次检查")
        wake.wait(5)
