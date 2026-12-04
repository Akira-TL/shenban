import sqlite3
from uuid import UUID, uuid5

from shenban.product.grants.models import GrantRecord, narrowed
from shenban.product.grants.store import load_record, operation, persist, revocation_event_id, update_record
from shenban.product.recovery.events import GrantRestriction, GrantRevocation, GrantTarget, LedgerEntry
from shenban.product.recovery.ledger import RecoveryError, append, binding
from shenban.product.report_exports.revocation import invalidate_grant

HISTORY = (
    "SELECT grant_id,revision,actor_id,operation_id,before_json,after_json,occurred_at FROM main.product_grant_history "
)


def remember_revocation(connection: sqlite3.Connection, record: GrantRecord) -> None:
    if binding(connection) is None:
        return
    identifier = revocation_event_id(record)
    if connection.execute("SELECT 1 FROM erasure.erasure_events WHERE event_id=?", (str(identifier),)).fetchone():
        return
    child = connection.execute(
        "SELECT owner_family_id,data_origin FROM product_children WHERE child_id=?", (record.child_id,)
    ).fetchone()
    if (
        record.status != "revoked"
        or record.authorization is not None
        or child is None
        or child[1] != record.data_origin
    ):
        raise RecoveryError("对象授权与撤回事实或儿童归属不一致")
    append(
        connection,
        GrantRevocation(
            job_id=identifier,
            grant_id=UUID(record.grant_id),
            child_id=UUID(record.child_id),
            family_id=child[0],
            guardian_id=UUID(record.guardian_id),
            relationship_id=UUID(record.relationship_id),
            subject_type=record.subject_type,
            subject_id=UUID(record.subject_id),
            data_origin=record.data_origin,
            revision=record.revision,
            grant_version=record.grant_version,
            grant_created_at=record.created_at,
            revoked_at=record.updated_at,
        ),
    )


def backfill_revocations(connection: sqlite3.Connection) -> None:
    if (
        connection.execute(
            "SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name='product_grant_history'"
        ).fetchone()
        is None
    ):
        return
    for grant_id, revision, actor, timestamp, content in connection.execute(
        "SELECT grant_id,revision,actor_id,occurred_at,after_json FROM main.product_grant_history "
        "WHERE json_extract(after_json,'$.status')='revoked' ORDER BY grant_id,revision"
    ):
        record = GrantRecord.model_validate_json(content)
        if (record.grant_id, record.revision, record.guardian_id, record.updated_at.timestamp()) != (
            grant_id,
            revision,
            actor,
            timestamp,
        ):
            raise RecoveryError("已有对象撤回与其历史版本不一致")
        remember_revocation(connection, record)


def matches(record: GrantRecord, event: GrantTarget) -> bool:
    return (
        record.grant_id,
        record.child_id,
        record.guardian_id,
        record.relationship_id,
        record.subject_type,
        record.subject_id,
        record.data_origin,
        record.created_at,
    ) == (
        str(event.grant_id),
        str(event.child_id),
        str(event.guardian_id),
        str(event.relationship_id),
        event.subject_type,
        str(event.subject_id),
        event.data_origin,
        event.grant_created_at,
    )


def restriction_id(grant_id: UUID, grant_version: int, operation_id: UUID) -> UUID:
    return uuid5(grant_id, f"grant.restricted:{grant_version}:{operation_id}")


def capture_restriction(
    connection: sqlite3.Connection, before: GrantRecord, after: GrantRecord, operation_id: str
) -> GrantRestriction | None:
    if (
        before.status != "active"
        or before.authorization is None
        or after.status not in ("active", "configured")
        or after.authorization == before.authorization
        or after.authorization != narrowed(before.authorization, after.configuration)
    ):
        return None
    child = connection.execute(
        "SELECT owner_family_id,data_origin FROM product_children WHERE child_id=?", (after.child_id,)
    ).fetchone()
    if child is None or child[1] != after.data_origin:
        raise RecoveryError("缩权记录与儿童归属不一致")
    grant_id, operation_key = UUID(after.grant_id), UUID(operation_id)
    event = GrantRestriction(
        job_id=restriction_id(grant_id, after.grant_version, operation_key),
        grant_id=grant_id,
        child_id=UUID(after.child_id),
        family_id=child[0],
        guardian_id=UUID(after.guardian_id),
        relationship_id=UUID(after.relationship_id),
        data_origin=after.data_origin,
        subject_type=after.subject_type,
        subject_id=UUID(after.subject_id),
        revision=after.revision,
        grant_version=after.grant_version,
        grant_created_at=after.created_at,
        operation_id=operation_key,
        authorization=after.authorization,
        restricted_at=after.updated_at,
    )
    if (
        not matches(before, event)
        or (after.revision, after.grant_version) != (before.revision + 1, before.grant_version + 1)
        or (after.status == "active") != (after.authorization is not None)
    ):
        raise RecoveryError("对象授权缩权的原范围或修订无法核对")
    return event


def append_restriction(connection: sqlite3.Connection, event: GrantRestriction) -> None:
    row = connection.execute(
        "SELECT command_json FROM erasure.erasure_events WHERE event_id=?", (str(event.job_id),)
    ).fetchone()
    if row is None:
        append(connection, event)
    elif LedgerEntry.model_validate_json(row[0]).root != event:
        raise RecoveryError("已有缩权清单与原授权操作不一致")


def remember_restriction(
    connection: sqlite3.Connection, before: GrantRecord, after: GrantRecord, operation_id: str
) -> None:
    if binding(connection) is not None:
        event = capture_restriction(connection, before, after, operation_id)
        if event is not None:
            append_restriction(connection, event)


def historical_restriction(connection: sqlite3.Connection, row: sqlite3.Row) -> GrantRestriction | None:
    if row["before_json"] is None:
        return None
    before = GrantRecord.model_validate_json(row["before_json"])
    after = GrantRecord.model_validate_json(row["after_json"])
    event = capture_restriction(connection, before, after, row["operation_id"])
    if event is None:
        return None
    if (row["grant_id"], row["revision"], row["actor_id"], row["occurred_at"]) != (
        after.grant_id,
        after.revision,
        after.guardian_id,
        after.updated_at.timestamp(),
    ):
        raise RecoveryError("已有对象缩权与其历史版本不一致")
    saved = operation(
        connection,
        after.guardian_id,
        after.child_id,
        operation_id=row["operation_id"],
        subject_type=after.subject_type,
        subject_id=after.subject_id,
    )
    if saved is None or (
        saved.result.grant_id,
        saved.result.revision,
        saved.result.grant_version,
        saved.result.status,
        saved.result.authorization,
        saved.result.updated_at,
    ) != (after.grant_id, after.revision, after.grant_version, after.status, after.authorization, after.updated_at):
        raise RecoveryError("已有对象缩权缺少匹配的原操作回执")
    return event


def backfill_restrictions(connection: sqlite3.Connection) -> None:
    if (
        connection.execute(
            "SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name='product_grant_history'"
        ).fetchone()
        is None
    ):
        return
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    rows = cursor.execute(
        HISTORY + "WHERE json_extract(before_json,'$.status')='active' "
        "AND json_extract(after_json,'$.status') IN ('active','configured') "
        "AND json_extract(before_json,'$.authorization') IS NOT json_extract(after_json,'$.authorization') "
        "ORDER BY grant_id,revision"
    )
    for row in rows:
        event = historical_restriction(connection, row)
        if event is not None:
            append_restriction(connection, event)


def require_revoked(record: GrantRecord, event: GrantRevocation) -> None:
    if (
        not matches(record, event)
        or (record.revision, record.grant_version, record.status, record.updated_at)
        != (event.revision, event.grant_version, "revoked", event.revoked_at)
        or record.authorization is not None
        or revocation_event_id(record) != event.job_id
    ):
        raise RecoveryError("恢复副本中的对象撤回版本与独立清单不一致")


def recovery_record(connection: sqlite3.Connection, event: GrantTarget) -> GrantRecord | None:
    child_id = str(event.child_id)
    child = connection.execute(
        "SELECT owner_family_id,data_origin FROM product_children WHERE child_id=?", (child_id,)
    ).fetchone()
    if child is None:
        return None
    if child != (str(event.family_id), event.data_origin):
        raise RecoveryError("恢复副本的儿童归属与对象授权清单不一致")
    record = load_record(connection, child_id, event.subject_type, str(event.subject_id))
    if record is None:
        if connection.execute("SELECT 1 FROM product_grants WHERE grant_id=?", (str(event.grant_id),)).fetchone():
            raise RecoveryError("恢复副本中的对象授权标识属于其他范围")
        return None
    if not matches(record, event):
        raise RecoveryError("恢复副本中的对象授权与清单不一致")
    return record


def apply_revocation(connection: sqlite3.Connection, event: GrantRevocation) -> None:
    record = recovery_record(connection, event)
    if record is None:
        return
    if record.revision < event.revision and record.grant_version < event.grant_version:
        restored = record.model_copy(
            update={
                "authorization": None,
                "status": "revoked",
                "revision": event.revision,
                "grant_version": event.grant_version,
                "updated_at": event.revoked_at,
            }
        )
        require_revoked(restored, event)
        identifier = str(event.job_id)
        persist(
            connection, record, restored, str(event.guardian_id), identifier, identifier, "grant.revocation_restored"
        )
    elif (record.revision, record.grant_version) == (event.revision, event.grant_version):
        require_revoked(record, event)
    elif record.revision > event.revision and record.grant_version > event.grant_version:
        prior = connection.execute(
            "SELECT after_json FROM product_grant_history WHERE grant_id=? AND revision=?",
            (record.grant_id, event.revision),
        ).fetchone()
        if prior is None:
            raise RecoveryError("恢复副本缺少可核对的对象撤回版本")
        require_revoked(GrantRecord.model_validate_json(prior[0]), event)
    else:
        raise RecoveryError("恢复副本中的对象授权修订与权限版本不一致")
    invalidate_grant(connection, record.child_id, record.grant_id, through_version=event.grant_version)


def has_original_restriction(connection: sqlite3.Connection, event: GrantRestriction) -> bool:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute(
        HISTORY + "WHERE grant_id=? AND revision=? AND operation_id=?",
        (str(event.grant_id), event.revision, str(event.operation_id)),
    ).fetchone()
    return row is not None and historical_restriction(connection, row) == event


def apply_restriction(connection: sqlite3.Connection, event: GrantRestriction) -> None:
    if event.job_id != restriction_id(event.grant_id, event.grant_version, event.operation_id):
        raise RecoveryError("对象授权缩权的清单编号与原操作不一致")
    record = recovery_record(connection, event)
    if record is None:
        return
    older = record.revision < event.revision
    newer = record.revision > event.revision
    if older != (record.grant_version < event.grant_version) or newer != (record.grant_version > event.grant_version):
        raise RecoveryError("恢复副本中的缩权修订与权限版本不一致")

    authorization = narrowed(record.authorization, event.authorization) if record.status == "active" else None
    if older:
        status = "configured" if record.status == "active" and authorization is None else record.status
        restored = record.model_copy(
            update={
                "authorization": authorization,
                "status": status,
                "revision": event.revision,
                "grant_version": event.grant_version,
                "updated_at": max(record.updated_at, event.restricted_at),
            }
        )
        update_record(connection, record, restored)
    elif authorization != record.authorization and not (newer and has_original_restriction(connection, event)):
        raise RecoveryError("缩权之后的授权版本缺少能够核对的原记录")
    invalidate_grant(connection, record.child_id, record.grant_id, through_version=event.grant_version - 1)
