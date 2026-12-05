import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException

from shenban.product.personal_voice.gateway import JobReceipt, TaskRef, VoiceApproval
from shenban.product.personal_voice.models import SafetyReceipt

MAX_JOBS = 32
MAX_SAMPLES = 32
MAX_STAGED_BYTES = 64_000_000
MAX_AUDIO_BYTES = 64_000_000
MAX_REQUESTS = 8192
TICKET_SECONDS = 180

SCHEMA = """
PRAGMA foreign_keys = ON;
PRAGMA secure_delete = ON;
PRAGMA max_page_count = 49152;
CREATE TABLE IF NOT EXISTS instance (id INTEGER PRIMARY KEY CHECK (id = 1), approval TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    submission TEXT,
    model_ref TEXT UNIQUE,
    safety TEXT,
    failed_code TEXT
);
CREATE TABLE IF NOT EXISTS samples (
    job_id TEXT NOT NULL REFERENCES jobs(job_id),
    sample_id TEXT NOT NULL,
    digest TEXT NOT NULL,
    duration_ms INTEGER NOT NULL,
    wav BLOB,
    PRIMARY KEY (job_id, sample_id)
);
CREATE TABLE IF NOT EXISTS evidence (
    reference TEXT PRIMARY KEY,
    consent_id TEXT NOT NULL UNIQUE,
    child_id TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS renders (
    request_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(job_id),
    model_ref TEXT NOT NULL REFERENCES jobs(model_ref),
    binding TEXT NOT NULL,
    audio_ref TEXT UNIQUE,
    traceability_ref TEXT,
    expires_at REAL,
    wav BLOB
);
"""


def now() -> datetime:
    return datetime.now(UTC)


class State:
    def __init__(self, database: Path, approval: VoiceApproval) -> None:
        self.db = sqlite3.connect(database, timeout=1)
        self.db.row_factory = sqlite3.Row
        try:
            self.db.executescript(SCHEMA)
            snapshot = approval.model_dump_json(by_alias=True)
            with self.db:
                self.db.execute("INSERT OR IGNORE INTO instance VALUES (1, ?)", (snapshot,))
                saved = self.db.execute("SELECT approval FROM instance WHERE id=1").fetchone()
                if saved[0] != snapshot:
                    raise ValueError("网关实例已绑定另一份批准配置")
        except BaseException:
            self.db.close()
            raise

    def job(self, job_id: UUID) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM jobs WHERE job_id=?", (str(job_id),)).fetchone()

    def require_job(self, job_id: UUID) -> sqlite3.Row:
        row = self.job(job_id)
        if row is None:
            raise HTTPException(404, "任务不存在")
        return row

    def new_job(self, job_id: UUID, status: str) -> None:
        if self.db.execute("SELECT count(*) FROM jobs").fetchone()[0] >= MAX_JOBS:
            raise HTTPException(507, "演示任务已达到实例上限")
        self.db.execute("INSERT INTO jobs (job_id,status) VALUES (?,?)", (str(job_id), status))

    def receipt(self, query: TaskRef) -> JobReceipt:
        row = self.require_job(query.job_id)
        safety = SafetyReceipt.model_validate_json(row["safety"]) if row["status"] == "succeeded" else None
        return JobReceipt(
            job_id=query.job_id,
            approval_ref=query.approval_ref,
            status="queued" if row["status"] == "staging" else row["status"],
            progress=100 if safety else None,
            safety=safety,
            failed_code=row["failed_code"],
        )

    def clear_audio(self, job_id: UUID) -> None:
        self.db.execute(
            "UPDATE renders SET wav=NULL, audio_ref=NULL, traceability_ref=NULL, expires_at=NULL WHERE job_id=?",
            (str(job_id),),
        )

    def expire_audio(self) -> None:
        self.db.execute(
            "UPDATE renders SET wav=NULL, audio_ref=NULL, traceability_ref=NULL, expires_at=NULL WHERE expires_at<=?",
            (now().timestamp(),),
        )

    def ready(self, job_id: UUID, model_ref: str) -> SafetyReceipt:
        job = self.require_job(job_id)
        if job["status"] != "succeeded" or job["model_ref"] != model_ref:
            raise HTTPException(409, "声线不可用")
        safety = SafetyReceipt.model_validate_json(job["safety"])
        if safety.model_ref != model_ref or safety.expires_at <= now():
            raise HTTPException(409, "声线回执不可用")
        return safety

    def sources(self, job_id: UUID) -> list[sqlite3.Row]:
        with closing(
            self.db.execute(
                "SELECT sample_id,digest,duration_ms,wav IS NOT NULL AS available FROM samples WHERE job_id=?",
                (str(job_id),),
            )
        ) as cursor:
            return cursor.fetchall()
