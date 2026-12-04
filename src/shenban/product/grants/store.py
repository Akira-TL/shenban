import sqlite3
from datetime import datetime
from uuid import UUID, uuid4, uuid5

from pydantic import ValidationError

from shenban.product.audit_schema import AuditDiff
from shenban.product.errors import ApiModel, ProductError
from shenban.product.grants.models import GrantOperation, GrantRecord, GrantStatus, SubjectType

GRANT_REVOKED = "grant.revoked"


class GrantEventPayload(ApiModel):
    grant_id: str
    child_id: str
    grant_version: int
    status: GrantStatus


def revocation_event_id(record: GrantRecord) -> UUID:
    return uuid5(UUID(record.grant_id), f"{GRANT_REVOKED}:{record.grant_version}")


def recorded_revocation_id(connection: sqlite3.Connection, record: GrantRecord) -> UUID | None:
    if record.status != "revoked":
        return None
    identifier = revocation_event_id(record)
    found = connection.execute(
        "SELECT payload_json FROM product_outbox WHERE event_id=? AND event_type=? "
        "AND resource_id=? AND child_id=? AND resource_version=? AND occurred_at=?",
        (
            str(identifier),
            GRANT_REVOKED,
            record.grant_id,
            record.child_id,
            record.grant_version,
            record.updated_at.timestamp(),
        ),
    ).fetchone()
    if found is None:
        return None
    try:
        payload = GrantEventPayload.model_validate_json(found[0])
    except ValidationError:
        return None
    actual = (payload.grant_id, payload.child_id, payload.grant_version, payload.status)
    expected = (record.grant_id, record.child_id, record.grant_version, record.status)
    return identifier if actual == expected else None


def load_record(
    connection: sqlite3.Connection,
    child_id: str,
    subject_type: SubjectType,
    subject_id: str,
) -> GrantRecord | None:
    row = connection.execute(
        "SELECT record_json, grant_id, guardian_id, status, revision, grant_version FROM product_grants "
        "WHERE child_id = ? AND subject_type = ? AND subject_id = ?",
        (child_id, subject_type, subject_id),
    ).fetchone()
    if row is None:
        return None
    try:
        value = GrantRecord.model_validate_json(row[0])
    except ValueError:
        raise ProductError(503, "SERVICE_UNAVAILABLE", "授权版本记录需要核对，请联系服务负责人") from None
    expected = (child_id, subject_type, subject_id, row[1], row[2], row[3], row[4], row[5])
    actual = (
        value.child_id,
        value.subject_type,
        value.subject_id,
        value.grant_id,
        value.guardian_id,
        value.status,
        value.revision,
        value.grant_version,
    )
    if expected != actual:
        raise ProductError(503, "SERVICE_UNAVAILABLE", "授权版本记录需要核对，请联系服务负责人")
    return value


def update_record(connection: sqlite3.Connection, before: GrantRecord, after: GrantRecord) -> None:
    changed = connection.execute(
        "UPDATE product_grants SET status = ?, revision = ?, grant_version = ?, record_json = ?, "
        "updated_at = ? WHERE grant_id = ? AND revision = ?",
        (
            after.status,
            after.revision,
            after.grant_version,
            after.model_dump_json(by_alias=True),
            after.updated_at.timestamp(),
            after.grant_id,
            before.revision,
        ),
    )
    if changed.rowcount != 1:
        raise ProductError(409, "REVISION_CONFLICT", "授权已经变化，请保留草稿后重新读取")


def persist(
    connection: sqlite3.Connection,
    before: GrantRecord | None,
    after: GrantRecord,
    actor_id: str,
    operation_id: str,
    request_id: str,
    action: str,
) -> None:
    if before is None:
        connection.execute(
            "INSERT INTO product_grants "
            "(grant_id, child_id, guardian_id, subject_type, subject_id, status, revision, grant_version, "
            "record_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                after.grant_id,
                after.child_id,
                after.guardian_id,
                after.subject_type,
                after.subject_id,
                after.status,
                after.revision,
                after.grant_version,
                after.model_dump_json(by_alias=True),
                after.created_at.timestamp(),
                after.updated_at.timestamp(),
            ),
        )
    else:
        update_record(connection, before, after)
    connection.execute(
        "INSERT INTO product_grant_history "
        "(grant_id, revision, actor_id, operation_id, before_json, after_json, occurred_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            after.grant_id,
            after.revision,
            actor_id,
            operation_id,
            before.model_dump_json(by_alias=True) if before is not None else None,
            after.model_dump_json(by_alias=True),
            after.updated_at.timestamp(),
        ),
    )
    fields = tuple(
        name
        for name, changed in (
            ("configuration", before is None or before.configuration != after.configuration),
            ("authorization", before is None or before.authorization != after.authorization),
            ("status", before is None or before.status != after.status),
            ("grantVersion", True),
        )
        if changed
    )
    connection.execute(
        "INSERT INTO product_audit_events "
        "(audit_id, actor_id, org_id, child_id, resource_type, resource_id, action, diff, purpose, "
        "request_id, server_time, result) VALUES (?, ?, NULL, ?, 'grant', ?, ?, ?, 'service', ?, ?, 'success')",
        (
            str(uuid4()),
            actor_id,
            after.child_id,
            after.grant_id,
            action,
            AuditDiff(fields=fields, revision=after.revision).model_dump_json(by_alias=True),
            request_id,
            after.updated_at.timestamp(),
        ),
    )
    revoked = after.status == "revoked"
    event_type = GRANT_REVOKED if revoked else "grant.changed"
    event_id = revocation_event_id(after) if revoked else uuid4()
    event = GrantEventPayload(
        grant_id=after.grant_id, child_id=after.child_id, grant_version=after.grant_version, status=after.status
    )
    connection.execute(
        "INSERT INTO product_outbox "
        "(event_id, event_type, resource_id, child_id, resource_version, occurred_at, payload_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            str(event_id),
            event_type,
            after.grant_id,
            after.child_id,
            after.grant_version,
            after.updated_at.timestamp(),
            event.model_dump_json(by_alias=True),
        ),
    )


def expire(connection: sqlite3.Connection, record: GrantRecord, now: datetime) -> GrantRecord:
    deadline = record.authorization.expires_at if record.authorization is not None else record.configuration.expires_at
    if record.status in ("revoked", "expired") or deadline > now:
        return record
    expired = record.model_copy(
        update={
            "authorization": None,
            "status": "expired",
            "revision": record.revision + 1,
            "grant_version": record.grant_version + 1,
            "updated_at": now,
        }
    )
    operation_id = str(uuid4())
    persist(connection, record, expired, record.guardian_id, operation_id, operation_id, "grant.expired")
    return expired


def operation(
    connection: sqlite3.Connection,
    actor_id: str,
    child_id: str,
    *,
    operation_id: str | None = None,
    subject_type: SubjectType | None = None,
    subject_id: str | None = None,
    key_digest: str | None = None,
    request_digest: str | None = None,
) -> GrantOperation | None:
    row = connection.execute(
        "SELECT p.request_digest, p.result_json, p.operation_id, c.data_origin "
        "FROM product_grant_operations p JOIN product_children c ON c.child_id = p.child_id "
        "WHERE p.actor_id = ? AND p.child_id = ? AND p.subject_type = ? AND p.subject_id = ? "
        "AND ((? IS NOT NULL AND p.operation_id = ?) OR (? IS NOT NULL AND p.key_digest = ?))",
        (actor_id, child_id, subject_type, subject_id, operation_id, operation_id, key_digest, key_digest),
    ).fetchone()
    if row is None:
        return None
    if request_digest is not None and row[0] != request_digest:
        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "原提交标识已用于不同的授权内容")
    try:
        value = GrantOperation.model_validate_json(row[1])
    except ValueError:
        raise ProductError(503, "SERVICE_UNAVAILABLE", "授权操作回执需要核对，请联系服务负责人") from None
    if (
        value.operation_id != row[2]
        or value.child_id != child_id
        or value.result.child_id != child_id
        or value.result.guardian_id != actor_id
        or value.result.subject_type != subject_type
        or value.result.subject_id != subject_id
        or value.result.data_origin != row[3]
    ):
        raise ProductError(503, "SERVICE_UNAVAILABLE", "授权操作回执需要核对，请联系服务负责人")
    return value
