import sqlite3
from datetime import UTC, datetime
from uuid import UUID

from shenban.product.consents.current import RECOVERY_FLOORS
from shenban.product.consents.models import ConsentImpactInput, ConsentImpactJob
from shenban.product.consents.schema import CONSENT_JOBS
from shenban.product.database import ProductSettings, connect
from shenban.product.personal_voice.consent_recovery import seal_withdrawn_consent
from shenban.product.recovery.events import ConsentWithdrawal
from shenban.product.report_exports.revocation import invalidate_consent


def seal_service_withdrawal(connection: sqlite3.Connection, child_id: str, guardian_id: str, consent_id: str) -> None:
    from shenban.product.devices.media.recording_store import discard_withdrawn

    invalidate_consent(connection, child_id, consent_id)
    discard_withdrawn(connection, child_id, guardian_id, consent_id)
    if (
        connection.execute(
            "SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name='product_device_playbacks'"
        ).fetchone()
        is None
    ):
        return
    cancelled = connection.execute(
        "UPDATE product_device_playbacks SET active=0,delivery='cancelled' "
        "WHERE active=1 AND start_dispatched=0 AND playback_id IN ("
        "SELECT p.playback_id FROM product_playback_attempts p JOIN product_expression_sessions s "
        "ON s.session_id=p.session_id AND s.actor_id=p.actor_id "
        "WHERE s.child_id=? AND s.guardian_id=? AND s.service_consent_id=?) RETURNING playback_id",
        (child_id, guardian_id, consent_id),
    ).fetchall()
    connection.executemany(
        "UPDATE product_device_playback_commands SET state='cancelled' WHERE playback_id=? "
        "AND dispatched_at IS NULL AND state IN ('queued','working')",
        cancelled,
    )


def capture_withdrawal(
    connection: sqlite3.Connection, job_id: str, current_revision_before: int | None = None
) -> ConsentWithdrawal:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute(
        "SELECT p.*,c.owner_family_id,c.data_origin AS child_origin,j.state_json,j.actor_id,j.child_id AS job_child_id "
        "FROM product_consent_jobs j JOIN product_consents p USING(consent_id) "
        "JOIN product_children c ON c.child_id=p.child_id WHERE j.job_id=?",
        (job_id,),
    ).fetchone()
    if (
        row is None
        or row["revoked_at"] is None
        or (row["actor_id"], row["job_child_id"], row["child_origin"])
        != (
            row["guardian_id"],
            row["child_id"],
            row["data_origin"],
        )
    ):
        raise ValueError("撤回记录与原用途及儿童归属不一致")
    state = ConsentImpactJob.model_validate_json(row["state_json"])
    revoked_at = datetime.fromtimestamp(row["revoked_at"], UTC)
    if (
        state.job_id,
        state.child_id,
        state.created_by,
        state.input_snapshot.consent_id,
        state.input_snapshot.purpose,
        state.input_snapshot.revoked_at,
    ) != (job_id, row["child_id"], row["guardian_id"], row["consent_id"], row["purpose"], revoked_at):
        raise ValueError("撤回回执与本次同意版本不一致")
    return ConsentWithdrawal(
        job_id=UUID(job_id),
        consent_id=row["consent_id"],
        guardian_id=row["guardian_id"],
        child_id=row["child_id"],
        family_id=row["owner_family_id"],
        purpose=row["purpose"],
        data_origin=row["data_origin"],
        policy_version=row["policy_version"],
        consent_revision=row["revision"],
        current_revision_before=current_revision_before,
        granted_at=datetime.fromtimestamp(row["granted_at"], UTC),
        consent_created_at=datetime.fromtimestamp(row["created_at"], UTC),
        revoked_at=revoked_at,
    )


def _scope(event: ConsentWithdrawal) -> tuple[str, str, str]:
    return str(event.guardian_id), str(event.child_id), event.purpose


def _withdraw_version(connection: sqlite3.Connection, event: ConsentWithdrawal) -> tuple[bool, bool]:
    row = connection.execute(
        "SELECT guardian_id,child_id,purpose,data_origin,policy_version,granted_at,created_at,revision,revoked_at "
        "FROM product_consents WHERE consent_id=?",
        (str(event.consent_id),),
    ).fetchone()
    if row is None:
        return False, False
    if row[:7] != (
        *_scope(event),
        event.data_origin,
        event.policy_version,
        event.granted_at.timestamp(),
        event.consent_created_at.timestamp(),
    ):
        raise ValueError("旧备份中的用途同意与撤回清单不一致")
    revision, previous = row[7:]
    revoked_at = event.revoked_at.timestamp()
    if previous is not None:
        if previous != revoked_at or revision < event.consent_revision:
            raise ValueError("旧备份中的撤回时间或修订与清单不一致")
        return True, False
    if revision >= event.consent_revision:
        raise ValueError("旧备份中的用途同意修订超出撤回前范围")
    connection.execute(
        "UPDATE product_consents SET revoked_at=?,revision=?,updated_at=MAX(updated_at,?) WHERE consent_id=?",
        (revoked_at, event.consent_revision, revoked_at, str(event.consent_id)),
    )
    return True, True


def _floor(connection: sqlite3.Connection, event: ConsentWithdrawal, revision: int) -> None:
    connection.execute(RECOVERY_FLOORS)
    connection.execute(
        "INSERT INTO product_consent_recovery_floors VALUES (?,?,?,?) "
        "ON CONFLICT(guardian_id,child_id,purpose) DO UPDATE SET revision=MAX(revision,excluded.revision)",
        (*_scope(event), revision),
    )


def _restore_current(connection: sqlite3.Connection, event: ConsentWithdrawal, changed: bool) -> str | None:
    scope, at = _scope(event), event.revoked_at.timestamp()
    after = event.current_revision_before + 1 if event.current_revision_before is not None else None
    if (
        connection.execute(
            "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='product_consent_current'"
        ).fetchone()
        is None
    ):
        _floor(connection, event, after or 1)
        return None
    row = connection.execute(
        "SELECT s.consent_id,s.revision,p.granted_at,p.created_at,p.guardian_id,p.child_id,p.purpose,p.data_origin "
        "FROM product_consent_current s "
        "JOIN product_consents p USING(consent_id) WHERE s.guardian_id=? AND s.child_id=? AND s.purpose=?",
        scope,
    ).fetchone()
    if row is None:
        _floor(connection, event, after or 1)
        return None
    if row[4:] != (*scope, event.data_origin):
        raise ValueError("旧备份中的当前同意指向了其他儿童、监护人或用途")
    identifier, revision, granted, created = row[:4]
    if identifier == str(event.consent_id):
        restored = max(revision + int(changed), after or 0)
        connection.execute(
            "UPDATE product_consent_current SET revision=?,updated_at=MAX(updated_at,?) "
            "WHERE guardian_id=? AND child_id=? AND purpose=? AND consent_id=?",
            (restored, at, *scope, identifier),
        )
        return None
    event_order = event.granted_at.timestamp(), event.consent_created_at.timestamp()
    existing_order = granted, created
    too_old = existing_order < event_order or (existing_order == event_order and (after is None or revision <= after))
    if after is not None and revision <= after:
        too_old = True
    if not too_old:
        return None
    connection.execute(
        "DELETE FROM product_consent_current WHERE guardian_id=? AND child_id=? AND purpose=? AND consent_id=?",
        (*scope, identifier),
    )
    _floor(connection, event, max(revision + 1, after or 0))
    return str(identifier)


def _restore_impact(connection: sqlite3.Connection, event: ConsentWithdrawal) -> None:
    connection.execute(CONSENT_JOBS)
    job_id, child, actor, consent = tuple(map(str, (event.job_id, event.child_id, event.guardian_id, event.consent_id)))
    previous = connection.execute(
        "SELECT job_id,actor_id,child_id,state_json FROM product_consent_jobs WHERE consent_id=?", (consent,)
    ).fetchone()
    source = ConsentImpactInput(consent_id=consent, purpose=event.purpose, revoked_at=event.revoked_at)
    if previous is not None:
        if (
            previous[:3] != (job_id, actor, child)
            or ConsentImpactJob.model_validate_json(previous[3]).input_snapshot != source
        ):
            raise ValueError("旧备份中的撤回任务与清单不一致")
        return
    value = ConsentImpactJob(
        job_id=job_id,
        child_id=child,
        input_snapshot=source,
        status="queued",
        created_at=event.revoked_at,
        updated_at=event.revoked_at,
        created_by=actor,
    )
    connection.execute(
        "INSERT INTO product_consent_jobs (job_id,consent_id,actor_id,child_id,state_json,created_at) "
        "VALUES (?,?,?,?,?,?)",
        (job_id, consent, actor, child, value.model_dump_json(by_alias=True), event.revoked_at.timestamp()),
    )


def restore_withdrawal(settings: ProductSettings, event: ConsentWithdrawal) -> None:
    with connect(settings) as connection:
        connection.execute("BEGIN IMMEDIATE")
        child = str(event.child_id)
        owner = connection.execute(
            "SELECT owner_family_id,data_origin FROM product_children WHERE child_id=?", (child,)
        ).fetchone()
        if owner is None:
            return
        if owner != (str(event.family_id), event.data_origin):
            raise ValueError("旧备份中的儿童归属与撤回清单不一致")
        present, changed = _withdraw_version(connection, event)
        superseded = _restore_current(connection, event, changed)
        seal_withdrawn_consent(connection, event, superseded)
        if present:
            _restore_impact(connection, event)
        if event.purpose == "service":
            guardian = str(event.guardian_id)
            seal_service_withdrawal(connection, child, guardian, str(event.consent_id))
            if superseded is not None:
                seal_service_withdrawal(connection, child, guardian, superseded)
