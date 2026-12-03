import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import UUID, uuid4

from shenban.product.audit_schema import AuditDiff
from shenban.product.database import ProductSettings, connect
from shenban.product.errors import ApiModel, ProductError
from shenban.product.identity.store import secret_digest
from shenban.product.ops_datasets.models import ConsentSnapshot, IsolationReport, SampleEvidence
from shenban.product.ops_datasets.policy import ProjectScope

VERSION = """
SELECT v.*, s.actor_id AS snapshot_actor, s.project_approval_ref,s.manifest_hash,s.sample_count,s.valid_until,
       b.reason_code,b.reason AS block_reason,b.blocked_at
FROM ops_dataset_versions v JOIN ops_dataset_snapshots s USING(snapshot_id)
LEFT JOIN ops_dataset_blocks b USING(dataset_version_id)
"""


@contextmanager
def transaction(settings: ProductSettings, *, write: bool = False) -> Iterator[sqlite3.Connection]:
    try:
        with connect(settings) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield conn
    except (sqlite3.Error, ValueError, OSError):
        raise ProductError(503, "OPS_EVIDENCE_UNAVAILABLE", "运营证据暂不可核对", retryable=True) from None


def instant(value: float) -> datetime:
    return datetime.fromtimestamp(value, UTC)


def missing() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "没有这个项目可读取的数据版本")


def check_revision(expected: int, row: sqlite3.Row) -> None:
    current = row["revision"] + int(row["blocked_at"] is not None)
    if expected != current:
        raise ProductError(409, "REVISION_CONFLICT", "数据版本状态已变化，请重新读取", current_revision=current)


def version(conn: sqlite3.Connection, project_id: UUID, identifier: UUID) -> sqlite3.Row:
    row = conn.execute(
        VERSION + " WHERE v.project_id=? AND v.dataset_version_id=?", (str(project_id), str(identifier))
    ).fetchone()
    if row is None:
        raise missing()
    return row


def snapshot(conn: sqlite3.Connection, scope: ProjectScope, identifier: UUID) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM ops_dataset_snapshots WHERE snapshot_id=? AND project_id=? AND org_id=? AND actor_id=?",
        (str(identifier), str(scope.approval.project_id), str(scope.approval.org_id), scope.identity.user_id),
    ).fetchone()
    if row is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前操作人准备的授权快照")
    return row


def snapshot_view(row: sqlite3.Row) -> ConsentSnapshot:
    return ConsentSnapshot(
        consent_snapshot_id=row["snapshot_id"],
        project_id=row["project_id"],
        manifest_hash=row["manifest_hash"],
        sample_count=row["sample_count"],
        created_at=instant(row["created_at"]),
        valid_until=instant(row["valid_until"]),
    )


def members(conn: sqlite3.Connection, snapshot_id: str) -> tuple[SampleEvidence, ...]:
    return tuple(
        SampleEvidence.model_validate_json(row[0])
        for row in conn.execute(
            "SELECT evidence_json FROM ops_dataset_samples WHERE snapshot_id=? ORDER BY sample_id", (snapshot_id,)
        )
    )


def isolation_report(conn: sqlite3.Connection, identifier: str | UUID | None) -> IsolationReport | None:
    if identifier is None:
        return None
    row = conn.execute("SELECT * FROM ops_dataset_isolation WHERE report_id=?", (str(identifier),)).fetchone()
    if row is None:
        return None
    return IsolationReport(
        isolation_report_id=row["report_id"],
        dataset_version_id=row["dataset_version_id"],
        manifest_hash=row["manifest_hash"],
        split=row["split"],
        passed=bool(row["passed"]),
        checked_at=instant(row["checked_at"]),
    )


def isolate(conn: sqlite3.Connection, row: sqlite3.Row, now: datetime) -> IsolationReport:
    collision = conn.execute(
        "SELECT 1 FROM ops_dataset_samples s JOIN ops_dataset_sources p "
        "ON (p.speaker_key=s.speaker_key OR p.child_id=s.child_id OR p.recording_sha256=s.recording_sha256) "
        "JOIN ops_dataset_versions prior ON prior.dataset_version_id=p.dataset_version_id "
        "WHERE s.snapshot_id=? AND prior.status='frozen' AND prior.split<>? LIMIT 1",
        (row["snapshot_id"], row["split"]),
    ).fetchone()
    report = IsolationReport(
        isolation_report_id=uuid4(),
        dataset_version_id=row["dataset_version_id"],
        manifest_hash=row["manifest_hash"],
        split=row["split"],
        passed=collision is None,
        checked_at=now,
    )
    conn.execute(
        "INSERT INTO ops_dataset_isolation VALUES (?,?,?,?,?,?)",
        (
            str(report.isolation_report_id),
            row["dataset_version_id"],
            row["manifest_hash"],
            row["split"],
            int(report.passed),
            now.timestamp(),
        ),
    )
    return report


def request_digest(resource: UUID | str, body: ApiModel) -> str:
    return secret_digest(f"{resource}\n{body.model_dump_json(by_alias=True)}")


def operation(conn: sqlite3.Connection, scope: ProjectScope, action: str, key: UUID, fingerprint: str) -> UUID | None:
    row = conn.execute(
        "SELECT digest,result_id FROM ops_dataset_operations WHERE actor_id=? AND action=? AND operation_id=?",
        (scope.identity.user_id, action, str(key)),
    ).fetchone()
    if row is None:
        return None
    if row["digest"] != fingerprint:
        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "该操作编号已用于不同请求")
    return UUID(row["result_id"])


def remember(
    conn: sqlite3.Connection, scope: ProjectScope, action: str, key: UUID, fingerprint: str, result: UUID
) -> None:
    conn.execute(
        "INSERT INTO ops_dataset_operations VALUES (?,?,?,?,?)",
        (scope.identity.user_id, action, str(key), fingerprint, str(result)),
    )


def audit(
    conn: sqlite3.Connection,
    scope: ProjectScope,
    resource: UUID,
    action: str,
    request_id: str,
    now: datetime,
    revision: int,
    fields: tuple[str, ...],
) -> None:
    conn.execute(
        "INSERT INTO product_audit_events (audit_id,actor_id,org_id,resource_type,resource_id,action,diff,purpose,"
        "request_id,server_time,result) VALUES (?,?,?,'dataset',?,?,?,'model_improvement',?,?,'success')",
        (
            str(uuid4()),
            scope.identity.user_id,
            str(scope.approval.org_id),
            str(resource),
            action,
            AuditDiff(fields=fields, revision=revision).model_dump_json(by_alias=True),
            request_id,
            now.timestamp(),
        ),
    )
