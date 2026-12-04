import sqlite3
from datetime import UTC, datetime
from uuid import UUID, uuid4

from shenban.product.audit_schema import AuditDiff
from shenban.product.deletion_requests import adaptations, whole_child
from shenban.product.deletion_requests.media import disposition
from shenban.product.deletion_requests.models import (
    DeletionJob,
    DeletionReceipt,
    DeletionResult,
    DeviceMediaDisposition,
    ImpactSummary,
    PreviewRequest,
)
from shenban.product.devices.media.erasure import pending_captures, pending_playbacks
from shenban.product.devices.media.erasure_bindings import pending_device_counts
from shenban.product.errors import ProductError
from shenban.product.grants.ownership import GrantOwner
from shenban.product.personal_voice import deletion as voice_erasure


def missing() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "没有当前账号可读取的资料删除申请")


def require_request_owner(row: sqlite3.Row, owner: GrantOwner) -> None:
    if (
        row["actor_id"],
        row["identity_provider"],
        row["identity_subject"],
        row["relationship_id"],
        row["relationship_revision"],
    ) != (
        owner.identity.user_id,
        owner.identity.identity_provider,
        owner.identity.identity_subject,
        owner.relationship_id,
        owner.relationship_revision,
    ):
        raise missing()


def operation(connection: sqlite3.Connection, actor_id: str, key: UUID) -> sqlite3.Row | None:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    return cursor.execute(
        "SELECT * FROM product_data_deletion_jobs WHERE actor_id=? AND operation_id=?", (actor_id, str(key))
    ).fetchone()


def by_id(connection: sqlite3.Connection, job_id: str) -> sqlite3.Row | None:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    return cursor.execute("SELECT * FROM product_data_deletion_jobs WHERE job_id=?", (job_id,)).fetchone()


def latest(
    connection: sqlite3.Connection, owner: GrantOwner, *, scope: PreviewRequest | None = None
) -> sqlite3.Row | None:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    query = (
        "SELECT * FROM product_data_deletion_jobs WHERE child_id=? AND actor_id=? AND relationship_id=? "
        "AND relationship_revision=? AND identity_provider=? AND identity_subject=? ORDER BY rowid DESC"
    )
    parameters = (
        owner.child_id,
        owner.identity.user_id,
        owner.relationship_id,
        owner.relationship_revision,
        owner.identity.identity_provider,
        owner.identity.identity_subject,
    )
    if scope is None:
        return cursor.execute(query + " LIMIT 1", parameters).fetchone()
    expected = (scope.child_id, scope.resource_types, scope.voice_version_id)
    for row in cursor.execute(query, parameters):
        saved = PreviewRequest.model_validate_json(row["scope_json"])
        if (saved.child_id, saved.resource_types, saved.voice_version_id) == expected:
            return row
    return None


def receipt(connection: sqlite3.Connection, row: sqlite3.Row) -> DeletionReceipt:
    scope = PreviewRequest.model_validate_json(row["scope_json"])
    devices = None
    if row["status"] != "succeeded":
        whole_child_id = row["child_id"] if scope.whole_child else None
        recordings = pending_captures(connection, whole_child_id) if whole_child_id is not None else 0
        playbacks = pending_playbacks(connection, row["job_id"], whole_child_id)
        bindings, pairings = (
            pending_device_counts(connection, row["job_id"], whole_child_id) if whole_child_id is not None else (0, 0)
        )
        if recordings or playbacks or bindings or pairings:
            devices = DeviceMediaDisposition(
                pending_recordings=recordings,
                pending_playbacks=playbacks,
                pending_bindings=bindings,
                pending_pairings=pairings,
            )
    job = DeletionJob(
        job_id=row["job_id"],
        child_id=row["child_id"],
        resource_types=scope.resource_types,
        status="queued" if row["status"] == "running" else row["status"],
        revision=row["revision"],
        result=DeletionResult.model_validate_json(row["result_json"]) if row["result_json"] is not None else None,
        media_disposition=disposition(connection, row["job_id"]) if scope.includes_recordings else None,
        model_disposition=adaptations.disposition(connection, row["job_id"]) if scope.includes_models else None,
        child_disposition=whole_child.disposition(connection, row["job_id"]) if scope.whole_child else None,
        device_media_disposition=devices,
        voice_disposition=voice_erasure.disposition(connection, row["job_id"]) if scope.includes_voices else None,
        voice_version_id=scope.voice_version_id,
        error_code=row["error_code"],
        created_at=datetime.fromtimestamp(row["created_at"], UTC),
        updated_at=datetime.fromtimestamp(row["updated_at"], UTC),
    )
    return DeletionReceipt(job=job, impact_summary=ImpactSummary.model_validate_json(row["impact_json"]))


def audit(connection: sqlite3.Connection, job: DeletionJob, actor_id: str, request_id: str, action: str) -> None:
    fields = ("resourceTypes", "status", "result")
    if job.voice_disposition is not None:
        fields += ("voiceDisposition",)
    diff = AuditDiff(fields=fields, revision=job.revision).model_dump_json(by_alias=True)
    connection.execute(
        "INSERT INTO product_audit_events "
        "(audit_id,actor_id,child_id,resource_type,resource_id,action,diff,purpose,request_id,server_time,result) "
        "VALUES (?,?,?,'deletion_request',?,?,?,'service',?,?,?)",
        (
            str(uuid4()),
            actor_id,
            str(job.child_id),
            str(job.job_id),
            f"deletion_request.{action}",
            diff,
            request_id,
            job.updated_at.timestamp(),
            "failed" if job.status == "failed" else "success",
        ),
    )
