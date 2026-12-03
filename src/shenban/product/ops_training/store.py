import hashlib
import sqlite3
from datetime import datetime
from uuid import UUID, uuid4

from shenban.product.audit_schema import AuditDiff
from shenban.product.errors import ApiModel, ProductError
from shenban.product.identity.store import secret_digest
from shenban.product.ops_datasets.policy import ProjectScope
from shenban.product.ops_datasets.store import instant
from shenban.product.ops_training.gateway import unavailable
from shenban.product.ops_training.models import (
    Binding,
    CancellationReason,
    Health,
    Run,
    RunInput,
    SchedulerLog,
    SchedulerReceipt,
)

TERMINAL = frozenset({"cancelled", "failed", "succeeded"})
NEW_STATUS = {
    "queued": frozenset({"queued", "running", "cancel_requested", *TERMINAL}),
    "running": frozenset({"running", "cancel_requested", *TERMINAL}),
    "cancel_requested": frozenset({"cancel_requested", *TERMINAL}),
}
BLOCKED_INPUTS = """
(SELECT count(*) FROM ops_dataset_versions d JOIN ops_dataset_snapshots s USING(snapshot_id)
 WHERE d.status='frozen' AND d.project_id=r.project_id AND d.org_id=r.org_id
   AND s.project_id=r.project_id AND s.org_id=r.org_id AND s.valid_until>?
   AND ((d.dataset_version_id=r.train_version_id AND d.split='train')
     OR (d.dataset_version_id=r.validation_version_id AND d.split='validation'))
   AND NOT EXISTS (SELECT 1 FROM ops_dataset_blocks b WHERE b.dataset_version_id=d.dataset_version_id))
<> CASE WHEN r.validation_version_id IS NULL THEN 1 ELSE 2 END
"""


def missing() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "没有这个项目可读取的训练任务")


def run_row(conn: sqlite3.Connection, identifier: UUID, project: UUID | None = None) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM ops_training_runs WHERE run_id=? AND (? IS NULL OR project_id=?)",
        (str(identifier), str(project) if project else None, str(project) if project else None),
    ).fetchone()
    if row is None:
        raise missing()
    return row


def check_revision(row: sqlite3.Row, expected: int) -> None:
    if row["revision"] != expected:
        raise ProductError(
            409, "REVISION_CONFLICT", "训练任务状态已有变化，请重新读取", current_revision=row["revision"]
        )


def fingerprint(inputs: RunInput) -> str:
    return hashlib.sha256(inputs.model_dump_json(by_alias=True).encode()).hexdigest()


def binding(row: sqlite3.Row) -> Binding:
    return Binding(
        run_id=row["run_id"], project_id=row["project_id"], org_id=row["org_id"], input_digest=row["input_digest"]
    )


def inputs(row: sqlite3.Row) -> RunInput:
    snapshot = RunInput.model_validate_json(row["input_json"])
    if (
        fingerprint(snapshot) != row["input_digest"]
        or str(snapshot.project_id) != row["project_id"]
        or str(snapshot.org_id) != row["org_id"]
        or str(snapshot.training.dataset_version_id) != row["train_version_id"]
        or (str(snapshot.evaluation_only.dataset_version_id) if snapshot.evaluation_only else None)
        != row["validation_version_id"]
    ):
        raise unavailable()
    return snapshot


def latest(row: sqlite3.Row) -> SchedulerReceipt | None:
    return SchedulerReceipt.model_validate_json(row["receipt_json"]) if row["receipt_json"] else None


def known_block(conn: sqlite3.Connection, row: sqlite3.Row, now: datetime) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM ops_training_runs r WHERE r.run_id=? AND " + BLOCKED_INPUTS,
            (row["run_id"], now.timestamp()),
        ).fetchone()
        is not None
    )


def cancellation_reason(conn: sqlite3.Connection, row: sqlite3.Row) -> CancellationReason | None:
    recorded = conn.execute("SELECT reason FROM ops_training_cancellations WHERE run_id=?", (row["run_id"],)).fetchone()
    return recorded[0] if recorded is not None else None


def view(conn: sqlite3.Connection, row: sqlite3.Row, configured: bool, now: datetime, *, detail: bool = False) -> Run:
    receipt = latest(row)
    health: Health = row["scheduler_health"] if configured else "unconfigured"
    logs = tuple(
        SchedulerLog.model_validate_json(entry[0])
        for entry in conn.execute(
            "SELECT log_json FROM ops_training_logs WHERE run_id=? ORDER BY sequence DESC LIMIT ?",
            (row["run_id"], 100 if detail else 3),
        )
    )
    reason = cancellation_reason(conn, row)
    blocked = reason == "inputs_blocked" or known_block(conn, row, now)
    return Run(
        run_id=row["run_id"],
        parent_run_id=row["parent_run_id"],
        project_id=row["project_id"],
        name=row["name"],
        input=inputs(row),
        input_digest=row["input_digest"],
        status=row["status"],
        scheduler_health=health,
        scheduler_status=receipt.status if receipt else None,
        observed_at=instant(row["observed_at"]) if row["observed_at"] is not None else None,
        progress=receipt.progress if receipt and health == "available" else None,
        logs=tuple(reversed(logs)),
        artifact=receipt.artifact if receipt and not blocked else None,
        error_code=receipt.error_code if receipt else None,
        inputs_blocked=blocked,
        cancellation_reason=reason,
        revision=row["revision"],
        created_at=instant(row["created_at"]),
        updated_at=instant(row["updated_at"]),
    )


def apply_receipt(conn: sqlite3.Connection, row: sqlite3.Row, receipt: SchedulerReceipt, now: datetime) -> None:
    if receipt.binding != binding(row):
        raise unavailable()
    previous = latest(row)
    if previous:
        if receipt.execution_id != previous.execution_id:
            raise unavailable()
        if receipt.sequence < previous.sequence:
            return
        if receipt.sequence == previous.sequence:
            if previous != receipt:
                raise unavailable()
            conn.execute(
                "UPDATE ops_training_runs SET scheduler_health='available',observed_at=? WHERE run_id=?",
                (now.timestamp(), row["run_id"]),
            )
            return
        allowed = NEW_STATUS.get(previous.status, frozenset({previous.status}))
        if receipt.status not in allowed or receipt.occurred_at < previous.occurred_at:
            raise unavailable()
        if previous.artifact and receipt.artifact != previous.artifact:
            raise unavailable()
    for entry in receipt.logs:
        found = conn.execute(
            "SELECT log_json FROM ops_training_logs WHERE run_id=? AND sequence=?", (row["run_id"], entry.sequence)
        ).fetchone()
        payload = entry.model_dump_json(by_alias=True)
        if found is not None and found[0] != payload:
            raise unavailable()
        conn.execute("INSERT OR IGNORE INTO ops_training_logs VALUES (?,?,?)", (row["run_id"], entry.sequence, payload))
    stored = receipt.model_dump_json(by_alias=True)
    conn.execute(
        "INSERT INTO ops_training_receipts VALUES (?,?,?,?)",
        (row["run_id"], receipt.sequence, stored, now.timestamp()),
    )
    status = receipt.status
    if row["status"] == "cancel_requested" and status not in TERMINAL:
        status = "cancel_requested"
    conn.execute(
        "UPDATE ops_training_runs SET status=?,scheduler_health='available',receipt_json=?,observed_at=?,"
        "revision=revision+1,updated_at=? WHERE run_id=?",
        (status, stored, now.timestamp(), now.timestamp(), row["run_id"]),
    )
    if status in TERMINAL:
        conn.execute(
            "UPDATE ops_training_cancellations SET next_attempt_at=NULL,lease_id=NULL WHERE run_id=?",
            (row["run_id"],),
        )


def remember_unknown(conn: sqlite3.Connection, row: sqlite3.Row, expected: int) -> None:
    conn.execute(
        "UPDATE ops_training_runs SET scheduler_health='unknown' WHERE run_id=? AND revision=?",
        (row["run_id"], expected),
    )


def request_digest(resource: UUID, body: ApiModel) -> str:
    return secret_digest(f"{resource}\n{body.model_dump_json(by_alias=True)}")


def previous_operation(
    conn: sqlite3.Connection, scope: ProjectScope, action: str, key: UUID, fingerprint: str
) -> UUID | None:
    result = conn.execute(
        "SELECT request_digest,run_id FROM ops_training_operations WHERE actor_id=? AND action=? AND operation_id=?",
        (scope.identity.user_id, action, str(key)),
    ).fetchone()
    if result is None:
        return None
    if result["request_digest"] != fingerprint:
        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "该操作编号已用于不同训练请求")
    return UUID(result["run_id"])


def remember_operation(
    conn: sqlite3.Connection,
    scope: ProjectScope,
    action: str,
    key: UUID,
    digest: str,
    run: UUID,
    reason: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO ops_training_operations VALUES (?,?,?,?,?,?)",
        (scope.identity.user_id, action, str(key), digest, str(run), reason),
    )


def audit(
    conn: sqlite3.Connection, scope: ProjectScope, run: UUID, action: str, request_id: str, now: datetime, revision: int
) -> None:
    conn.execute(
        "INSERT INTO product_audit_events (audit_id,actor_id,org_id,resource_type,resource_id,action,diff,purpose,"
        "request_id,server_time,result) VALUES (?,?,?,'training_run',?,?,?,'model_improvement',?,?,'success')",
        (
            str(uuid4()),
            scope.identity.user_id,
            str(scope.approval.org_id),
            str(run),
            action,
            AuditDiff(fields=("status",), revision=revision).model_dump_json(by_alias=True),
            request_id,
            now.timestamp(),
        ),
    )
