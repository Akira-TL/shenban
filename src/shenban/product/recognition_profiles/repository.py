import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from shenban.asr.personal.contracts import PersonalResult
from shenban.product.adaptation.models import Candidate, FrozenJobInput
from shenban.product.audit_schema import AuditDiff
from shenban.product.errors import ProductError

SCHEMA = """
CREATE TABLE IF NOT EXISTS product_recognition_profile_activation (
    child_id TEXT PRIMARY KEY REFERENCES product_children(child_id),
    active_id TEXT REFERENCES product_recognition_profile_versions(profile_id),
    disabled_id TEXT REFERENCES product_recognition_profile_versions(profile_id),
    changes INTEGER NOT NULL CHECK(changes>0)
);
CREATE TABLE IF NOT EXISTS product_recognition_profile_operations (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    expected_revision INTEGER NOT NULL CHECK(expected_revision>0),
    requested_active INTEGER NOT NULL CHECK(requested_active IN (0,1)),
    PRIMARY KEY(actor_id,operation_id)
);
"""

SELECT_PROFILE = (
    "SELECT c.*, v.version, j.snapshot_json FROM product_recognition_profile_versions v "
    "JOIN product_recognition_candidates c ON v.profile_id=c.profile_id AND v.child_id=c.child_id "
    "JOIN product_adaptation_jobs j ON j.job_id=c.job_id AND j.child_id=c.child_id "
    "AND j.consent_id=c.consent_id AND j.result_ref=c.profile_id AND j.status='succeeded' "
)


@dataclass(frozen=True)
class ProfileRecord:
    candidate: Candidate
    frozen: FrozenJobInput
    version: int
    verified_at: datetime

    @property
    def model_version(self) -> str:
        model = self.frozen.policy.model
        return f"{model.repo_id}@{model.revision}/personal/{self.candidate.profile_id}"


@dataclass(frozen=True)
class Activation:
    active_id: UUID | None = None
    disabled_id: UUID | None = None
    changes: int = 0


def profile(connection: sqlite3.Connection, child: UUID, identifier: UUID | None = None) -> ProfileRecord | None:
    query = SELECT_PROFILE + (
        "WHERE v.child_id=? AND NOT EXISTS ("
        "SELECT 1 FROM product_data_deletion_adaptations d WHERE d.adaptation_id=j.job_id) "
    )
    values: tuple[str, ...] = (str(child),)
    if identifier is not None:
        query += "AND v.profile_id=? "
        values += (str(identifier),)
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute(query + "ORDER BY v.version DESC LIMIT 1", values).fetchone()
    if row is None:
        return None
    return ProfileRecord(
        candidate=Candidate(
            profile_id=row["profile_id"],
            job_id=row["job_id"],
            child_id=row["child_id"],
            consent_id=row["consent_id"],
            artifact=row["artifact"],
            evaluation=PersonalResult.model_validate_json(row["evaluation_json"]),
        ),
        frozen=FrozenJobInput.model_validate_json(row["snapshot_json"]),
        version=int(row["version"]),
        verified_at=datetime.fromtimestamp(row["created_at"], UTC),
    )


def activation(connection: sqlite3.Connection, child: UUID) -> Activation:
    row = connection.execute(
        "SELECT active_id,disabled_id,changes FROM product_recognition_profile_activation WHERE child_id=?",
        (str(child),),
    ).fetchone()
    if row is None:
        return Activation()
    return Activation(UUID(row[0]) if row[0] else None, UUID(row[1]) if row[1] else None, int(row[2]))


def previous(
    connection: sqlite3.Connection, actor: str, key: UUID, child: UUID, revision: int, requested: bool
) -> bool:
    row = connection.execute(
        "SELECT child_id,expected_revision,requested_active FROM product_recognition_profile_operations "
        "WHERE actor_id=? AND operation_id=?",
        (actor, str(key)),
    ).fetchone()
    if row is None:
        return False
    if row != (str(child), revision, int(requested)):
        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "此操作标识已用于不同的档案启停请求。")
    return True


def remember(
    connection: sqlite3.Connection, actor: str, key: UUID, child: UUID, revision: int, requested: bool
) -> None:
    connection.execute(
        "INSERT INTO product_recognition_profile_operations "
        "(actor_id,operation_id,child_id,expected_revision,requested_active) VALUES (?,?,?,?,?)",
        (actor, str(key), str(child), revision, int(requested)),
    )


def change(
    connection: sqlite3.Connection,
    record: ProfileRecord,
    actor: str,
    active: bool,
    next_revision: int,
    now: datetime,
    request_id: str,
) -> None:
    child, identifier = str(record.candidate.child_id), str(record.candidate.profile_id)
    enabled, disabled = (identifier, None) if active else (None, identifier)
    connection.execute(
        "INSERT INTO product_recognition_profile_activation(child_id,active_id,disabled_id,changes) VALUES (?,?,?,1) "
        "ON CONFLICT(child_id) DO UPDATE SET active_id=excluded.active_id,disabled_id=excluded.disabled_id,"
        "changes=product_recognition_profile_activation.changes+1",
        (child, enabled, disabled),
    )
    diff = AuditDiff(fields=("active", "status"), revision=next_revision)
    connection.execute(
        "INSERT INTO product_audit_events (audit_id,actor_id,child_id,resource_type,resource_id,action,diff,purpose,"
        "request_id,server_time,result) "
        "VALUES (?,?,?,'recognition_profile',?,?,?,'recognition_adaptation',?,?,'success')",
        (
            str(uuid4()),
            actor,
            child,
            identifier,
            "recognition_profile.enabled" if active else "recognition_profile.disabled",
            diff.model_dump_json(),
            request_id,
            now.timestamp(),
        ),
    )
