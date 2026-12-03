import sqlite3
from uuid import UUID

from shenban.product.grants.models import GrantRecord
from shenban.product.grants.store import load_record, persist, revocation_event_id
from shenban.product.recovery.events import GrantRevocation
from shenban.product.recovery.ledger import RecoveryError, append, binding
from shenban.product.report_exports.revocation import invalidate_grant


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


def matches(record: GrantRecord, event: GrantRevocation) -> bool:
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


def require_revoked(record: GrantRecord, event: GrantRevocation) -> None:
    if (
        not matches(record, event)
        or (record.revision, record.grant_version, record.status, record.updated_at)
        != (event.revision, event.grant_version, "revoked", event.revoked_at)
        or record.authorization is not None
        or revocation_event_id(record) != event.job_id
    ):
        raise RecoveryError("恢复副本中的对象撤回版本与独立清单不一致")


def apply_revocation(connection: sqlite3.Connection, event: GrantRevocation) -> None:
    child_id = str(event.child_id)
    child = connection.execute(
        "SELECT owner_family_id,data_origin FROM product_children WHERE child_id=?", (child_id,)
    ).fetchone()
    if child is None:
        return
    if child != (str(event.family_id), event.data_origin):
        raise RecoveryError("恢复副本的儿童归属与对象撤回清单不一致")
    record = load_record(connection, child_id, event.subject_type, str(event.subject_id))
    if record is None:
        if connection.execute("SELECT 1 FROM product_grants WHERE grant_id=?", (str(event.grant_id),)).fetchone():
            raise RecoveryError("恢复副本中的对象授权标识属于其他范围")
        return
    if not matches(record, event):
        raise RecoveryError("恢复副本中的对象授权与撤回清单不一致")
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
    invalidate_grant(connection, child_id, record.grant_id, through_version=event.grant_version)
