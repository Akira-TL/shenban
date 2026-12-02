import os
import sqlite3
import stat
from datetime import datetime
from pathlib import Path
from typing import Literal
from uuid import UUID

from shenban.product.adaptation import process, repository
from shenban.product.adaptation.policy import REPOSITORY
from shenban.product.database import ProductSettings
from shenban.product.deletion_requests.inventory import TARGETS, target_parameters
from shenban.product.deletion_requests.models import ModelDisposition, PreviewRequest
from shenban.product.errors import ProductError
from shenban.product.recordings.files import private_directory

Procedure = Literal["idle", "waiting", "completed"]
JOBS = "SELECT adaptation_id FROM product_data_deletion_adaptations WHERE job_id=?"
PROFILES = "SELECT profile_id FROM product_data_deletion_adaptations WHERE job_id=? AND profile_id IS NOT NULL"


def register(connection: sqlite3.Connection, scope: PreviewRequest, job_id: str) -> int:
    connection.execute(
        TARGETS + "INSERT INTO product_data_deletion_adaptations(adaptation_id,job_id,profile_id) "
        "SELECT a.job_id,?,c.profile_id FROM adaptation a LEFT JOIN product_recognition_candidates c USING(job_id)",
        (*target_parameters(scope), job_id),
    )
    return int(connection.execute("SELECT changes()").fetchone()[0])


def restrict(connection: sqlite3.Connection, job_id: str, child_id: str, now: datetime) -> None:
    connection.execute(
        "INSERT OR IGNORE INTO product_data_deletion_operations(actor_id,operation_id,kind) "
        f"SELECT actor_id,operation_id,'adaptation' FROM product_adaptation_operations WHERE job_id IN ({JOBS})",
        (job_id,),
    )
    connection.execute(
        "INSERT INTO product_recognition_profile_activation(child_id,active_id,disabled_id,changes) "
        f"SELECT ?,NULL,NULL,1 WHERE EXISTS ({PROFILES}) ON CONFLICT(child_id) DO UPDATE SET "
        f"active_id=CASE WHEN active_id IN ({PROFILES}) THEN NULL ELSE active_id END, "
        f"disabled_id=CASE WHEN disabled_id IN ({PROFILES}) THEN NULL ELSE disabled_id END,changes=changes+1",
        (child_id, job_id, job_id, job_id),
    )
    active = connection.execute(
        "SELECT adaptation_id FROM product_data_deletion_adaptations d JOIN product_adaptation_jobs j "
        "ON j.job_id=d.adaptation_id WHERE d.job_id=? AND j.child_id=? AND j.status IN ('queued','running')",
        (job_id, child_id),
    ).fetchall()
    for (identifier,) in active:
        stored = repository.lookup(connection, UUID(identifier))
        if stored is None:
            raise invalid_target()
        if stored.view.status == "queued":
            repository.transition(connection, stored, "cancelled", now)
        elif stored.view.status == "running":
            repository.transition(connection, stored, "cancelling", now, phase=stored.view.phase, claim=stored.claim)


def invalid_target() -> ProductError:
    return ProductError(409, "DELETION_TARGET_CHANGED", "个人适配任务或产物与已核对的处置范围不一致")


def run_identity(name: str, identifier: UUID) -> UUID:
    prefix = f"run-{identifier}-"
    if not name.startswith(prefix):
        raise invalid_target()
    try:
        claim = UUID(name[len(prefix) :])
    except ValueError:
        raise invalid_target() from None
    if name != prefix + str(claim):
        raise invalid_target()
    return claim


def run_folders(root: Path, identifier: UUID, artifact: str | None) -> tuple[Path, ...]:
    if artifact is not None:
        parts = Path(artifact).parts
        if len(parts) != 2 or parts[1] != "adapter":
            raise invalid_target()
        run_identity(parts[0], identifier)
    try:
        fd = private_directory(root)
    except FileNotFoundError:
        return ()
    try:
        with os.scandir(fd) as entries:
            return tuple(
                process.run_directory(root, identifier, str(run_identity(item.name, identifier)))
                for item in entries
                if item.name.startswith(f"run-{identifier}-")
            )
    finally:
        os.close(fd)


def erase_log(identifier: UUID) -> None:
    name = f"personal-adaptation-{identifier}.log"
    try:
        directory = os.open(REPOSITORY / "logs", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        return
    try:
        try:
            info = os.stat(name, dir_fd=directory, follow_symlinks=False)
        except FileNotFoundError:
            return
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_nlink != 1
        ):
            raise invalid_target()
        os.unlink(name, dir_fd=directory)
        os.fsync(directory)
    finally:
        os.close(directory)


def dispose_next(
    connection: sqlite3.Connection,
    settings: ProductSettings,
    job_id: str,
    child_id: str,
    now: datetime,
    *,
    restoring: bool = False,
) -> Procedure:
    target = connection.execute(
        "SELECT d.adaptation_id,d.profile_id,j.child_id,j.status,c.profile_id,c.artifact "
        "FROM product_data_deletion_adaptations d LEFT JOIN product_adaptation_jobs j ON j.job_id=d.adaptation_id "
        "LEFT JOIN product_recognition_candidates c ON c.job_id=d.adaptation_id "
        "WHERE d.job_id=? AND d.disposed_at IS NULL ORDER BY d.adaptation_id LIMIT 1",
        (job_id,),
    ).fetchone()
    if target is None:
        return "idle"
    identifier, profile, owned, status, current_profile, artifact = target
    if owned != child_id or profile != current_profile:
        raise invalid_target()
    if status in ("queued", "running") or (status == "cancelling" and not restoring):
        return "waiting"
    job = UUID(identifier)
    for run in run_folders(process.storage_root(settings), job, artifact):
        if not process.purge_run(run):
            return "waiting"
    if status == "cancelling":
        stored = repository.lookup(connection, job)
        if stored is None:
            raise invalid_target()
        repository.transition(connection, stored, "cancelled", now)
    if not restoring:
        erase_log(job)
    connection.execute(
        "UPDATE product_data_deletion_adaptations SET disposed_at=? WHERE adaptation_id=?",
        (now.timestamp(), identifier),
    )
    return "completed"


def disposition(connection: sqlite3.Connection, job_id: str) -> ModelDisposition:
    jobs, disposed, profiles = connection.execute(
        "SELECT count(*),count(disposed_at),count(profile_id) FROM product_data_deletion_adaptations WHERE job_id=?",
        (job_id,),
    ).fetchone()
    return ModelDisposition(jobs=jobs, jobs_disposed=disposed, profiles=profiles)


def erase_rows(connection: sqlite3.Connection, job_id: str, child_id: str) -> tuple[int, int]:
    dropped = connection.execute(
        f"DELETE FROM product_recognition_profile_versions WHERE child_id=? AND profile_id IN ({PROFILES})",
        (child_id, job_id),
    ).rowcount
    connection.execute(
        f"DELETE FROM product_recognition_candidates WHERE child_id=? AND job_id IN ({JOBS})", (child_id, job_id)
    )
    connection.execute(f"DELETE FROM product_adaptation_operations WHERE job_id IN ({JOBS})", (job_id,))
    connection.execute(
        "UPDATE product_adaptation_jobs SET parent_job_id=NULL,revision=revision+1 "
        f"WHERE child_id=? AND parent_job_id IN ({JOBS}) AND job_id NOT IN ({JOBS})",
        (child_id, job_id, job_id),
    )
    removed = connection.execute(
        f"DELETE FROM product_adaptation_jobs WHERE child_id=? AND job_id IN ({JOBS})", (child_id, job_id)
    ).rowcount
    expected = disposition(connection, job_id)
    if (removed, dropped) != (expected.jobs, expected.profiles):
        raise invalid_target()
    return removed, dropped
