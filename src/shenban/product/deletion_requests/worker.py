import logging
import sqlite3
from datetime import datetime
from threading import Event
from uuid import uuid4

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.deletion_requests import adaptations, repository, whole_child
from shenban.product.deletion_requests.disposal import erase_expressions
from shenban.product.deletion_requests.media import dispose_next, disposition, erase_samples
from shenban.product.deletion_requests.models import DeletionResult, PreviewRequest
from shenban.product.deletion_requests.proofs import local_disposal
from shenban.product.errors import ProductError
from shenban.product.grants.ownership import owner_scope


def process(access: ProductAccess, identifier: str) -> None:
    try:
        while advance(access, identifier):
            pass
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
        identity = access.identities.identity(connection, row["actor_id"], now=now)
        owner = owner_scope(connection, access.settings, identity, row["child_id"], now, include_archived=True)
        repository.require_request_owner(row, owner)
        if not local_disposal(access, owner):
            raise ProductError(503, "SERVICE_UNAVAILABLE", "当前处置环境已变化")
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

    connection.execute("UPDATE product_data_deletion_jobs SET status='running' WHERE job_id=?", (identifier,))
    expressions = erase_expressions(connection, identifier, row["invalidated_exports"])
    result = expressions
    if scope.includes_models:
        files = disposition(connection, identifier)
        adapted, versions = adaptations.erase_rows(connection, identifier, child_id)
        samples = erase_samples(connection, identifier, child_id, now)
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


def maintain(access: ProductAccess, stop: Event, wake: Event) -> None:
    while not stop.is_set():
        wake.clear()
        try:
            with connect(access.settings) as connection:
                jobs = connection.execute(
                    "SELECT job_id FROM product_data_deletion_jobs WHERE status='queued' ORDER BY created_at LIMIT 16"
                ).fetchall()
            for (identifier,) in jobs:
                if stop.is_set():
                    return
                process(access, str(identifier))
        except (OSError, sqlite3.Error, ProductError):
            logging.getLogger(__name__).warning("资料删除队列暂不可执行，将再次检查")
        wake.wait(5)
