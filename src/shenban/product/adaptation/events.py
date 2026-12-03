import sqlite3
from uuid import UUID, uuid5

from shenban.product.adaptation.models import AdaptationJob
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


def stage_ready_event(connection: sqlite3.Connection, completed: AdaptationJob) -> None:
    profile = completed.result_ref
    if not connection.in_transaction or completed.status != "succeeded" or profile is None:
        raise ValueError("就绪事件必须与已验证档案及真实任务结果同事务写入")
    row = connection.execute(
        "SELECT v.version, c.created_at, j.updated_at " + READY_PROFILE,
        (str(completed.job_id), str(profile), str(completed.child_id), str(completed.consent_id)),
    ).fetchone()
    occurred_at = completed.updated_at.timestamp()
    if row is None or (row[1], row[2]) != (occurred_at, occurred_at):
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
            row[0],
            occurred_at,
            payload.model_dump_json(by_alias=True),
        ),
    )
