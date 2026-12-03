import sqlite3
from datetime import datetime
from uuid import UUID

from shenban.product.errors import ProductError
from shenban.product.ops_datasets import store as dataset_store
from shenban.product.ops_datasets.models import FrozenDataset
from shenban.product.ops_datasets.service import Datasets
from shenban.product.ops_releases.contracts import Evidence
from shenban.product.ops_training import store as training_store


def blocked() -> ProductError:
    return ProductError(409, "RELEASE_SOURCES_BLOCKED", "本机发布来源的冻结证据或当前用途授权未能核对")


def has_table(conn: sqlite3.Connection, name: str) -> bool:
    return (
        conn.execute("SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name=?", (name,)).fetchone() is not None
    )


def local_datasets(
    conn: sqlite3.Connection, datasets: Datasets, org_id: UUID, snapshot: Evidence, now: datetime
) -> dict[UUID, FrozenDataset]:
    if not has_table(conn, "ops_dataset_versions"):
        return {}
    local: dict[UUID, FrozenDataset] = {}
    for identifier in snapshot.dataset_version_ids:
        origin = conn.execute(
            "SELECT project_id,org_id FROM ops_dataset_versions WHERE dataset_version_id=?", (str(identifier),)
        ).fetchone()
        if origin is None:
            continue
        if origin["org_id"] != str(org_id):
            raise blocked()
        project = UUID(origin["project_id"])
        row = dataset_store.version(conn, project, identifier)
        author = datasets.access.identities.identity(conn, row["snapshot_actor"], now=now)
        scope = datasets.authority.require_identity(conn, author, project, "ops.datasets.write", now)
        if scope.approval.org_id != org_id:
            raise blocked()
        frozen, _ = datasets.frozen(conn, scope, identifier, row["split"])
        local[identifier] = frozen
    return local


def matching_runs(conn: sqlite3.Connection, artifact_hash: str) -> set[UUID]:
    runs: set[UUID] = set()
    for table in ("ops_training_runs", "ops_training_receipts"):
        if has_table(conn, table):
            runs.update(
                UUID(row[0])
                for row in conn.execute(
                    f"SELECT DISTINCT run_id FROM {table} WHERE CASE WHEN json_valid(receipt_json) "
                    "THEN json_extract(receipt_json,'$.artifact.artifactHash') END=?",
                    (artifact_hash,),
                )
            )
    return runs


def require_live_sources(
    conn: sqlite3.Connection, datasets: Datasets, org_id: UUID, snapshot: Evidence, now: datetime
) -> None:
    try:
        local = local_datasets(conn, datasets, org_id, snapshot, now)
        for identifier in matching_runs(conn, snapshot.artifact_hash):
            row = training_store.run_row(conn, identifier)
            if (
                row["org_id"] != str(org_id)
                or row["status"] != "succeeded"
                or training_store.cancellation_reason(conn, row) == "inputs_blocked"
                or training_store.known_block(conn, row, now)
            ):
                raise blocked()
            receipt = training_store.latest(row)
            if (
                receipt is None
                or receipt.binding != training_store.binding(row)
                or receipt.artifact is None
                or receipt.artifact.artifact_hash != snapshot.artifact_hash
                or receipt.occurred_at > now
            ):
                raise blocked()
            inputs = training_store.inputs(row)
            for fixed in (inputs.training, inputs.evaluation_only):
                if fixed is not None and local.get(fixed.dataset_version_id) != fixed:
                    raise blocked()
    except (sqlite3.Error, ProductError, ValueError, LookupError, TypeError, OverflowError, OSError):
        raise blocked() from None
