import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from shenban.asr.personal.contracts import PersonalResult
from shenban.product.adaptation.models import Action, AdaptationJob, Candidate, FrozenJobInput, Phase, Status
from shenban.product.audit_schema import AuditDiff
from shenban.product.collections.models import CollectionView
from shenban.product.errors import ProductError
from shenban.product.outbox_schema import OUTBOX_SCHEMA
from shenban.product.recognition_profiles import versions

SCHEMA = (
    OUTBOX_SCHEMA
    + """
CREATE TABLE IF NOT EXISTS product_adaptation_jobs (
    sequence INTEGER PRIMARY KEY,
    job_id TEXT NOT NULL UNIQUE,
    collection_id TEXT NOT NULL REFERENCES product_collections(collection_id),
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    consent_id TEXT NOT NULL REFERENCES product_consents(consent_id),
    snapshot_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('queued','running','cancelling','succeeded','failed','cancelled')),
    phase TEXT CHECK(phase IN ('preparing','modeling','training','validating')),
    revision INTEGER NOT NULL CHECK(revision>=1),
    parent_job_id TEXT REFERENCES product_adaptation_jobs(job_id),
    result_ref TEXT,
    evaluation_json TEXT,
    error_code TEXT,
    claim_token TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    created_by TEXT NOT NULL REFERENCES identity_users(user_id),
    request_id TEXT NOT NULL,
    CHECK((status IN ('running','cancelling'))=(claim_token IS NOT NULL)),
    CHECK((status='failed')=(error_code IS NOT NULL)),
    CHECK((status='succeeded')=(result_ref IS NOT NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS product_adaptation_active ON product_adaptation_jobs(collection_id)
    WHERE status IN ('queued','running','cancelling');
CREATE INDEX IF NOT EXISTS product_adaptation_collection ON product_adaptation_jobs(collection_id,sequence DESC);
CREATE INDEX IF NOT EXISTS product_adaptation_work ON product_adaptation_jobs(status,sequence);
CREATE TABLE IF NOT EXISTS product_adaptation_operations (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('build','cancel','retry')),
    target_id TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    job_id TEXT NOT NULL REFERENCES product_adaptation_jobs(job_id),
    PRIMARY KEY(actor_id,operation_id)
);
CREATE TABLE IF NOT EXISTS product_recognition_candidates (
    profile_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL UNIQUE REFERENCES product_adaptation_jobs(job_id),
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    consent_id TEXT NOT NULL REFERENCES product_consents(consent_id),
    artifact TEXT NOT NULL,
    evaluation_json TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TRIGGER IF NOT EXISTS product_candidate_erase_ready_event
AFTER DELETE ON product_recognition_candidates
BEGIN
    DELETE FROM product_outbox WHERE event_type='profile.ready'
    AND resource_id=OLD.profile_id AND child_id=OLD.child_id;
END;
"""
)


@dataclass(frozen=True)
class StoredJob:
    view: AdaptationJob
    frozen: FrozenJobInput
    claim: str | None
    request_id: str


@dataclass(frozen=True)
class Operation:
    action: Action
    target: UUID
    digest: str
    job: UUID


def entry(row: sqlite3.Row) -> StoredJob:
    frozen = FrozenJobInput.model_validate_json(row["snapshot_json"])
    return StoredJob(
        view=AdaptationJob(
            job_id=row["job_id"],
            collection_id=row["collection_id"],
            child_id=row["child_id"],
            consent_id=row["consent_id"],
            input_snapshot=frozen.summary,
            status=row["status"],
            phase=row["phase"],
            revision=row["revision"],
            parent_job_id=row["parent_job_id"],
            result_ref=row["result_ref"],
            error_code=row["error_code"],
            created_at=datetime.fromtimestamp(row["created_at"], UTC),
            updated_at=datetime.fromtimestamp(row["updated_at"], UTC),
            created_by=row["created_by"],
        ),
        frozen=frozen,
        claim=row["claim_token"],
        request_id=row["request_id"],
    )


def lookup(connection: sqlite3.Connection, identifier: UUID) -> StoredJob | None:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute("SELECT * FROM product_adaptation_jobs WHERE job_id=?", (str(identifier),)).fetchone()
    return entry(row) if row is not None else None


def erasing(connection: sqlite3.Connection, identifier: UUID) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM product_data_deletion_adaptations WHERE adaptation_id=?", (str(identifier),)
        ).fetchone()
        is not None
    )


def latest(connection: sqlite3.Connection, collection: UUID, *, active: bool = False) -> StoredJob | None:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    clause = (
        "AND status IN ('queued','running','cancelling') "
        if active
        else "AND NOT EXISTS (SELECT 1 FROM product_data_deletion_adaptations d WHERE d.adaptation_id=j.job_id) "
    )
    row = cursor.execute(
        "SELECT j.* FROM product_adaptation_jobs j WHERE collection_id=? " + clause + "ORDER BY sequence DESC LIMIT 1",
        (str(collection),),
    ).fetchone()
    return entry(row) if row is not None else None


def equivalent_candidate(connection: sqlite3.Connection, collection: UUID, frozen: FrozenJobInput) -> bool:
    rows = connection.execute(
        "SELECT snapshot_json FROM product_adaptation_jobs j WHERE collection_id=? AND status='succeeded' "
        "AND NOT EXISTS (SELECT 1 FROM product_data_deletion_adaptations d WHERE d.adaptation_id=j.job_id)",
        (str(collection),),
    )
    for row in rows:
        previous = FrozenJobInput.model_validate_json(row[0])
        if previous.policy == frozen.policy and previous.samples == frozen.samples:
            return True
    return False


def insert(
    connection: sqlite3.Connection,
    collection: CollectionView,
    frozen: FrozenJobInput,
    now: datetime,
    request_id: str,
    parent: UUID | None = None,
) -> StoredJob:
    job_id = uuid4()
    connection.execute(
        "INSERT INTO product_adaptation_jobs (job_id,collection_id,child_id,consent_id,snapshot_json,status,"
        "revision,parent_job_id,created_at,updated_at,created_by,request_id) "
        "VALUES (?,?,?,?,?,'queued',1,?,?,?,?,?)",
        (
            str(job_id),
            str(collection.collection_id),
            str(collection.child_id),
            str(collection.consent_id),
            frozen.model_dump_json(),
            str(parent) if parent is not None else None,
            now.timestamp(),
            now.timestamp(),
            frozen.authority.actor_id,
            request_id,
        ),
    )
    stored = lookup(connection, job_id)
    assert stored is not None
    audit(connection, stored.view, request_id)
    return stored


def operation(connection: sqlite3.Connection, actor: str, key: UUID) -> Operation | None:
    if connection.execute(
        "SELECT 1 FROM product_data_deletion_operations WHERE actor_id=? AND operation_id=? AND kind='adaptation'",
        (actor, str(key)),
    ).fetchone():
        raise ProductError(404, "RESOURCE_NOT_FOUND", "本次适配操作已进入资料处置")
    row = connection.execute(
        "SELECT action,target_id,request_digest,job_id FROM product_adaptation_operations "
        "WHERE actor_id=? AND operation_id=?",
        (actor, str(key)),
    ).fetchone()
    return Operation(row[0], UUID(row[1]), row[2], UUID(row[3])) if row is not None else None


def remember(connection: sqlite3.Connection, actor: str, key: UUID, acted: Operation) -> None:
    connection.execute(
        "INSERT INTO product_adaptation_operations (actor_id,operation_id,action,target_id,request_digest,job_id) "
        "VALUES (?,?,?,?,?,?)",
        (actor, str(key), acted.action, str(acted.target), acted.digest, str(acted.job)),
    )


def transition(
    connection: sqlite3.Connection,
    current: StoredJob,
    status: Status,
    now: datetime,
    *,
    phase: Phase | None = None,
    error: str | None = None,
    result: UUID | None = None,
    claim: str | None = None,
    request_id: str | None = None,
    actor_id: str | None = None,
    evaluation: PersonalResult | None = None,
) -> StoredJob:
    connection.execute(
        "UPDATE product_adaptation_jobs SET status=?,phase=?,error_code=?,result_ref=?,claim_token=?,evaluation_json=?,"
        "revision=revision+1,updated_at=? WHERE job_id=?",
        (
            status,
            phase,
            error,
            str(result) if result is not None else None,
            claim,
            evaluation.model_dump_json() if evaluation is not None else None,
            now.timestamp(),
            str(current.view.job_id),
        ),
    )
    changed = lookup(connection, current.view.job_id)
    assert changed is not None
    audit(connection, changed.view, request_id or current.request_id, actor_id)
    return changed


def publish(connection: sqlite3.Connection, candidate: Candidate, now: datetime) -> None:
    connection.execute(
        "INSERT INTO product_recognition_candidates "
        "(profile_id,job_id,child_id,consent_id,artifact,evaluation_json,created_at) VALUES (?,?,?,?,?,?,?)",
        (
            str(candidate.profile_id),
            str(candidate.job_id),
            str(candidate.child_id),
            str(candidate.consent_id),
            candidate.artifact,
            candidate.evaluation.model_dump_json(),
            now.timestamp(),
        ),
    )
    versions.register(connection, candidate.profile_id)


def audit(connection: sqlite3.Connection, view: AdaptationJob, request_id: str, actor_id: str | None = None) -> None:
    diff = AuditDiff(fields=("status", "phase", "resultRef"), revision=view.revision).model_dump_json()
    connection.execute(
        "INSERT INTO product_audit_events (audit_id,actor_id,child_id,resource_type,resource_id,action,"
        "diff,purpose,request_id,server_time,result) VALUES (?,?,?,'adaptation_job',?,?,?,?,?,?,?)",
        (
            str(uuid4()),
            actor_id or str(view.created_by),
            str(view.child_id),
            str(view.job_id),
            f"adaptation.{view.status}",
            diff,
            view.kind,
            request_id,
            view.updated_at.timestamp(),
            "failure" if view.status == "failed" else "success",
        ),
    )
