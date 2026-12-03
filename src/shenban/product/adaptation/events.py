import sqlite3
from uuid import UUID, uuid5

from pydantic import ValidationError

from shenban.product.adaptation.models import AdaptationJob, ProfileReadyReceipt
from shenban.product.errors import ApiModel

PROFILE_READY = "profile.ready"
READY_PROFILE = """
FROM product_recognition_candidates c
JOIN product_recognition_profile_versions v ON v.profile_id=c.profile_id AND v.child_id=c.child_id
JOIN product_adaptation_jobs j ON j.job_id=c.job_id AND j.child_id=c.child_id
    AND j.consent_id=c.consent_id AND j.result_ref=c.profile_id
WHERE j.job_id=? AND c.profile_id=? AND j.child_id=? AND j.consent_id=?
  AND j.status='succeeded' AND j.phase='validating' AND j.evaluation_json IS NOT NULL
"""


class ProfileReadyEvent(ApiModel):
    job_id: UUID


def ready_event_id(profile_id: UUID) -> UUID:
    return uuid5(profile_id, PROFILE_READY)


def recorded_version(connection: sqlite3.Connection, job: AdaptationJob, profile: UUID) -> int | None:
    row = connection.execute(
        "SELECT v.version, c.created_at, j.updated_at " + READY_PROFILE,
        (str(job.job_id), str(profile), str(job.child_id), str(job.consent_id)),
    ).fetchone()
    occurred_at = job.updated_at.timestamp()
    if row is None or (row[1], row[2]) != (occurred_at, occurred_at):
        return None
    return row[0]


def stage_ready_event(connection: sqlite3.Connection, completed: AdaptationJob) -> None:
    profile = completed.result_ref
    if not connection.in_transaction or completed.status != "succeeded" or profile is None:
        raise ValueError("就绪事件必须与已验证档案及真实任务结果同事务写入")
    version = recorded_version(connection, completed, profile)
    if version is None:
        raise ValueError("档案版本与适配完成回执不一致")
    payload = ProfileReadyEvent(job_id=completed.job_id)
    connection.execute(
        "INSERT INTO product_outbox "
        "(event_id,event_type,resource_id,child_id,resource_version,occurred_at,payload_json) "
        "VALUES (?,?,?,?,?,?,?)",
        (
            str(ready_event_id(profile)),
            PROFILE_READY,
            str(profile),
            str(completed.child_id),
            version,
            completed.updated_at.timestamp(),
            payload.model_dump_json(by_alias=True),
        ),
    )


def with_ready_event(connection: sqlite3.Connection, job: AdaptationJob) -> AdaptationJob:
    profile = job.result_ref
    if job.status != "succeeded" or profile is None:
        return job
    version = recorded_version(connection, job, profile)
    if version is None:
        return job
    event_id = ready_event_id(profile)
    row = connection.execute(
        "SELECT payload_json FROM product_outbox WHERE event_id=? AND event_type=? AND resource_id=? "
        "AND child_id=? AND resource_version=? AND occurred_at=?",
        (str(event_id), PROFILE_READY, str(profile), str(job.child_id), version, job.updated_at.timestamp()),
    ).fetchone()
    if row is None:
        return job
    try:
        payload = ProfileReadyEvent.model_validate_json(row[0])
    except ValidationError:
        return job
    if payload.job_id != job.job_id:
        return job
    receipt = ProfileReadyReceipt(event_id=event_id, profile_id=profile, version=version)
    return job.model_copy(update={"ready_event": receipt})
