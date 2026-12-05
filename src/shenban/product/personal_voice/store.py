import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from pydantic import ValidationError

from shenban.product.audit_schema import AuditDiff
from shenban.product.errors import ProductError
from shenban.product.identity.store import secret_digest
from shenban.product.outbox_schema import OUTBOX_SCHEMA
from shenban.product.personal_voice.models import (
    JobInput,
    JobSummary,
    PersonalVoice,
    SafetyReceipt,
    VoiceJob,
    VoiceReadyEvent,
    VoiceReadyReceipt,
)

SCHEMA = (
    OUTBOX_SCHEMA
    + """
CREATE TABLE IF NOT EXISTS product_voice_jobs (
    job_id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL,
    collection_id TEXT NOT NULL,
    consent_id TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    parent_job_id TEXT,
    result_ref TEXT,
    input_json TEXT NOT NULL,
    status TEXT NOT NULL,
    progress INTEGER,
    error_code TEXT,
    staged INTEGER NOT NULL DEFAULT 0,
    contacted INTEGER NOT NULL DEFAULT 0,
    submitted INTEGER NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL,
    available_at REAL NOT NULL,
    lease_id TEXT,
    lease_until REAL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    request_id TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS product_voice_jobs_claim ON product_voice_jobs(status, available_at, created_at);
CREATE INDEX IF NOT EXISTS product_voice_jobs_batch ON product_voice_jobs(collection_id, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS product_voice_jobs_live ON product_voice_jobs(collection_id)
WHERE status IN ('queued','running','validating','cancel_requested');
CREATE TABLE IF NOT EXISTS product_voice_job_operations (
    actor_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    binding TEXT NOT NULL,
    job_id TEXT NOT NULL,
    PRIMARY KEY(actor_id,operation_id)
);
CREATE TABLE IF NOT EXISTS product_voice_profiles (
    voice_id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL,
    consent_id TEXT NOT NULL,
    job_id TEXT NOT NULL UNIQUE,
    version_id TEXT NOT NULL UNIQUE,
    version INTEGER NOT NULL,
    result_json TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 1,
    revocation_state TEXT NOT NULL DEFAULT 'active',
    disposition_after REAL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    UNIQUE(child_id,version)
);
CREATE TABLE IF NOT EXISTS product_voice_selections (
    child_id TEXT PRIMARY KEY,
    voice_id TEXT NOT NULL,
    version_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS product_voice_playback_revisions (
    playback_id TEXT PRIMARY KEY REFERENCES product_playback_attempts(playback_id) ON DELETE CASCADE,
    voice_revision INTEGER NOT NULL CHECK(voice_revision>=1)
);
CREATE TABLE IF NOT EXISTS product_voice_guardian_proofs (
    proof_digest TEXT PRIMARY KEY,
    voice_id TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    relationship_id TEXT NOT NULL,
    relationship_revision INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    enabled INTEGER NOT NULL,
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS product_voice_guardian_gateway_evidence (
    evidence_digest TEXT PRIMARY KEY NOT NULL,
    expires_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS product_voice_guardian_gateway_evidence_expiry
    ON product_voice_guardian_gateway_evidence(expires_at);
"""
)


def remember_guardian_evidence(
    connection: sqlite3.Connection, evidence_ref: UUID, expires_at: datetime, now: datetime
) -> bool:
    connection.execute("DELETE FROM product_voice_guardian_gateway_evidence WHERE expires_at<=?", (now.timestamp(),))
    inserted = connection.execute(
        "INSERT INTO product_voice_guardian_gateway_evidence(evidence_digest,expires_at) VALUES (?,?) "
        "ON CONFLICT(evidence_digest) DO NOTHING",
        (secret_digest(str(evidence_ref)), expires_at.timestamp()),
    )
    return inserted.rowcount == 1


def missing() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "当前工作区无法访问这份个人声线资料。")


def query(connection: sqlite3.Connection) -> sqlite3.Cursor:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    return cursor


def job_row(connection: sqlite3.Connection, identifier: UUID) -> sqlite3.Row | None:
    return query(connection).execute("SELECT * FROM product_voice_jobs WHERE job_id=?", (str(identifier),)).fetchone()


def latest(connection: sqlite3.Connection, collection: UUID) -> sqlite3.Row | None:
    return (
        query(connection)
        .execute(
            "SELECT * FROM product_voice_jobs WHERE collection_id=? ORDER BY created_at DESC,rowid DESC LIMIT 1",
            (str(collection),),
        )
        .fetchone()
    )


def view(row: sqlite3.Row, inputs: JobInput | None = None) -> VoiceJob:
    source = inputs or JobInput.model_validate_json(row["input_json"])
    return VoiceJob(
        job_id=row["job_id"],
        child_id=row["child_id"],
        collection_id=row["collection_id"],
        consent_id=row["consent_id"],
        input_snapshot=JobSummary(
            plan_version_id=source.approval.plan_version_id,
            approval_ref=source.approval.approval_ref,
            sample_count=len(source.samples),
        ),
        status=row["status"],
        progress=row["progress"],
        revision=row["revision"],
        parent_job_id=row["parent_job_id"],
        result_ref=row["result_ref"],
        error_code=row["error_code"],
        created_at=datetime.fromtimestamp(row["created_at"], UTC),
        updated_at=datetime.fromtimestamp(row["updated_at"], UTC),
        created_by=row["actor_id"],
    )


def with_ready_event(connection: sqlite3.Connection, job: VoiceJob) -> VoiceJob:
    if job.status != "succeeded" or job.result_ref is None:
        return job
    row = connection.execute(
        "SELECT e.event_id,e.payload_json,p.version_id,p.version FROM product_voice_profiles p "
        "JOIN product_outbox e ON e.event_type='voice.ready' AND e.resource_id=p.voice_id "
        "AND e.child_id=p.child_id AND e.resource_version=p.version AND e.occurred_at=p.created_at "
        "WHERE p.voice_id=? AND p.job_id=? AND p.child_id=? AND p.consent_id=? "
        "AND p.revocation_state='active' AND p.created_at=?",
        (
            str(job.result_ref),
            str(job.job_id),
            str(job.child_id),
            str(job.consent_id),
            job.updated_at.timestamp(),
        ),
    ).fetchone()
    if row is None:
        return job
    try:
        event = VoiceReadyEvent.model_validate_json(row[1])
        receipt = VoiceReadyReceipt(event_id=row[0], voice_id=job.result_ref, version_id=row[2], version=row[3])
    except ValidationError:
        return job
    if (event.job_id, event.voice_id, event.version_id) != (job.job_id, receipt.voice_id, receipt.version_id):
        return job
    return job.model_copy(update={"ready_event": receipt})


@dataclass(frozen=True)
class Profile:
    voice: PersonalVoice
    safety: SafetyReceipt
    job: UUID
    inputs: JobInput
    revocation: str


def profile(connection: sqlite3.Connection, identifier: UUID) -> Profile | None:
    row = (
        query(connection)
        .execute(
            "SELECT p.*,j.input_json FROM product_voice_profiles p JOIN product_voice_jobs j USING(job_id) "
            "WHERE p.voice_id=?",
            (str(identifier),),
        )
        .fetchone()
    )
    if row is None:
        return None
    inputs = JobInput.model_validate_json(row["input_json"])
    safety = SafetyReceipt.model_validate_json(row["result_json"])
    voice = PersonalVoice(
        voice_id=row["voice_id"],
        child_id=row["child_id"],
        version_id=row["version_id"],
        version=row["version"],
        consent_id=row["consent_id"],
        source_sample_ids=tuple(item.sample_id for item in inputs.samples),
        safety_report_id=safety.safety_report_id,
        label="样例克隆音色" if inputs.approval.data_origin == "synthetic" else "我的专属声音",
        enabled=bool(row["enabled"]),
        revision=row["revision"],
    )
    return Profile(voice, safety, UUID(row["job_id"]), inputs, row["revocation_state"])


def operation(connection: sqlite3.Connection, actor: str, key: UUID, binding: str) -> UUID | None:
    row = connection.execute(
        "SELECT binding,job_id FROM product_voice_job_operations WHERE actor_id=? AND operation_id=?",
        (actor, str(key)),
    ).fetchone()
    if row is None:
        return None
    if row[0] != binding:
        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "此操作编号已经用于另一项声线任务。")
    return UUID(row[1])


def remember(connection: sqlite3.Connection, actor: str, key: UUID, binding: str, identifier: UUID) -> None:
    connection.execute(
        "INSERT INTO product_voice_job_operations (actor_id,operation_id,binding,job_id) VALUES (?,?,?,?)",
        (actor, str(key), binding, str(identifier)),
    )


def audit(
    connection: sqlite3.Connection,
    actor: str,
    child: UUID,
    resource: str,
    identifier: UUID,
    action: str,
    fields: tuple[str, ...],
    revision: int,
    request_id: str,
    now: datetime,
) -> None:
    diff = AuditDiff(fields=fields, revision=revision).model_dump_json(by_alias=True)
    connection.execute(
        "INSERT INTO product_audit_events (audit_id,actor_id,child_id,resource_type,resource_id,"
        "action,diff,purpose,request_id,server_time,result) VALUES (?,?,?,?,?,?,?,'voice_synthesis',?,?,'success')",
        (str(uuid4()), actor, str(child), resource, str(identifier), action, diff, request_id, now.timestamp()),
    )


def publish(connection: sqlite3.Connection, row: sqlite3.Row, safety: SafetyReceipt, now: datetime) -> UUID:
    identifier, version_id = uuid4(), uuid4()
    child = row["child_id"]
    version = connection.execute(
        "SELECT coalesce(max(version),0)+1 FROM product_voice_profiles WHERE child_id=?", (child,)
    ).fetchone()[0]
    connection.execute(
        "INSERT INTO product_voice_profiles (voice_id,child_id,consent_id,job_id,version_id,version,result_json,"
        "created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (
            str(identifier),
            child,
            row["consent_id"],
            row["job_id"],
            str(version_id),
            version,
            safety.model_dump_json(),
            now.timestamp(),
            now.timestamp(),
        ),
    )
    audit(
        connection,
        row["actor_id"],
        UUID(child),
        "voice_profile",
        identifier,
        "voice.ready",
        ("status",),
        1,
        row["request_id"],
        now,
    )
    event = VoiceReadyEvent(voice_id=identifier, version_id=version_id, job_id=UUID(row["job_id"]))
    connection.execute(
        "INSERT INTO product_outbox "
        "(event_id,event_type,resource_id,child_id,resource_version,occurred_at,payload_json) "
        "VALUES (?,'voice.ready',?,?,?,?,?)",
        (str(uuid4()), str(identifier), child, version, now.timestamp(), event.model_dump_json(by_alias=True)),
    )
    return identifier
