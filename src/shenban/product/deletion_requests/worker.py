import logging
import sqlite3
from threading import Event
from uuid import uuid4

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.deletion_requests import repository
from shenban.product.deletion_requests.disposal import erase_expressions
from shenban.product.deletion_requests.models import PreviewRequest
from shenban.product.deletion_requests.proofs import verify_scope
from shenban.product.errors import ProductError
from shenban.product.grants.ownership import owner_scope


def process(access: ProductAccess, identifier: str) -> None:
    try:
        with connect(access.settings) as connection:
            connection.execute("PRAGMA secure_delete=ON")
            connection.execute("BEGIN IMMEDIATE")
            row = repository.by_id(connection, identifier)
            if row is None or row["status"] != "queued":
                return
            now = access.clock()
            identity = access.identities.identity(connection, row["actor_id"], now=now)
            owner = owner_scope(connection, access.settings, identity, row["child_id"], now, include_archived=True)
            repository.require_request_owner(row, owner)
            verify_scope(access, owner, PreviewRequest.model_validate_json(row["scope_json"]))
            connection.execute("UPDATE product_data_deletion_jobs SET status='running' WHERE job_id=?", (identifier,))
            result = erase_expressions(connection, identifier, row["invalidated_exports"])
            connection.execute(
                "UPDATE product_data_deletion_jobs SET status='succeeded',revision=revision+1,"
                "result_json=?,updated_at=? WHERE job_id=?",
                (result.model_dump_json(), access.clock().timestamp(), identifier),
            )
            done = repository.by_id(connection, identifier)
            if done is None:
                raise repository.missing()
            repository.audit(connection, repository.receipt(done).job, identity.user_id, str(uuid4()), "succeeded")
    except ProductError as error:
        failed(access, identifier, error.code)
    except sqlite3.IntegrityError:
        failed(access, identifier, "DELETION_STORAGE_CONFLICT")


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
            repository.audit(connection, repository.receipt(row).job, row["actor_id"], str(uuid4()), "failed")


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
