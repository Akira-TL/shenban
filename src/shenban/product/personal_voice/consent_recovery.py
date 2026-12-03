import sqlite3
from datetime import UTC, datetime
from uuid import UUID

from shenban.product.recovery.events import ConsentWithdrawal, VoiceDisabled

VOICE_PROFILE = "product_voice_profiles"

_AFFECTED_JOBS = """
SELECT job_id FROM product_voice_jobs j WHERE j.child_id=? AND
json_extract(j.input_json,'$.authority.guardian_id')=? AND (
    (?='voice_synthesis' AND j.consent_id=?) OR EXISTS (
        SELECT 1 FROM json_each(j.input_json,'$.authority.consent_bindings') binding
        WHERE json_extract(binding.value,'$.purpose')=? AND json_extract(binding.value,'$.consent_id')=?
    ) OR EXISTS (
        SELECT 1 FROM json_each(j.input_json,'$.reuses') reuse
        JOIN json_each(reuse.value,'$.recognition.consent_bindings') binding
        WHERE json_extract(binding.value,'$.purpose')=? AND json_extract(binding.value,'$.consent_id')=?
    )
)
"""


def voice_store_exists(connection: sqlite3.Connection) -> bool:
    return (
        connection.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?", (VOICE_PROFILE,)).fetchone()
        is not None
    )


def seal_withdrawn_consent(
    connection: sqlite3.Connection, event: ConsentWithdrawal, superseded: str | None = None
) -> None:
    if not voice_store_exists(connection):
        return
    _seal(connection, event, str(event.consent_id))
    if superseded is not None and superseded != str(event.consent_id):
        _seal(connection, event, superseded)


def _seal(connection: sqlite3.Connection, event: ConsentWithdrawal, consent: str) -> None:
    child, guardian = str(event.child_id), str(event.guardian_id)
    keys = child, guardian, event.purpose, consent, event.purpose, consent, event.purpose, consent
    at = event.revoked_at.timestamp()
    connection.execute(
        "UPDATE product_voice_profiles SET enabled=0,"
        "revocation_state=CASE WHEN revocation_state='active' THEN 'pending' ELSE revocation_state END,"
        "disposition_after=CASE WHEN revocation_state='active' THEN ? ELSE disposition_after END,"
        "revision=revision+1,updated_at=MAX(updated_at,?) WHERE child_id=? "
        f"AND (enabled=1 OR revocation_state='active') AND job_id IN ({_AFFECTED_JOBS})",
        (at, at, child, *keys),
    )
    connection.execute(
        "DELETE FROM product_voice_guardian_proofs WHERE voice_id IN ("
        f"SELECT voice_id FROM product_voice_profiles WHERE child_id=? AND job_id IN ({_AFFECTED_JOBS}))",
        (child, *keys),
    )
    connection.execute(
        "UPDATE product_voice_jobs SET status=CASE WHEN contacted=0 AND lease_id IS NULL "
        "THEN 'cancelled' ELSE 'cancel_requested' END,progress=NULL,"
        "error_code='VOICE_CONSENT_REVOKED',revision=revision+1,updated_at=MAX(updated_at,?),available_at=? "
        f"WHERE status IN ('queued','running','validating') AND job_id IN ({_AFFECTED_JOBS})",
        (at, at, *keys),
    )


def capture_disabled_voice(connection: sqlite3.Connection, audit_id: str) -> VoiceDisabled:
    row = connection.execute(
        "SELECT p.voice_id,p.version_id,p.child_id,c.owner_family_id,c.data_origin,"
        "json_extract(a.diff,'$.revision'),a.server_time FROM product_audit_events a "
        "JOIN product_voice_profiles p ON p.voice_id=a.resource_id AND p.child_id=a.child_id "
        "JOIN product_children c ON c.child_id=p.child_id "
        "WHERE a.audit_id=? AND a.resource_type='voice_profile' AND a.action='voice.disabled' "
        "AND a.result='success' AND json_extract(a.diff,'$.revision')<=p.revision",
        (audit_id,),
    ).fetchone()
    if row is None:
        raise ValueError("缺少可核对的个人声线停用审计")
    return VoiceDisabled(
        job_id=UUID(audit_id),
        voice_id=row[0],
        version_id=row[1],
        child_id=row[2],
        family_id=row[3],
        data_origin=row[4],
        revision=row[5],
        disabled_at=datetime.fromtimestamp(row[6], UTC),
    )


def apply_disabled_voice(connection: sqlite3.Connection, event: VoiceDisabled) -> None:
    if not voice_store_exists(connection):
        return
    voice_id = str(event.voice_id)
    row = connection.execute(
        "SELECT p.child_id,p.version_id,p.revision,p.enabled,c.owner_family_id,c.data_origin "
        "FROM product_voice_profiles p JOIN product_children c ON c.child_id=p.child_id WHERE p.voice_id=?",
        (voice_id,),
    ).fetchone()
    if row is None:
        return
    if (row[0], row[1], row[4], row[5]) != (
        str(event.child_id),
        str(event.version_id),
        str(event.family_id),
        event.data_origin,
    ):
        raise ValueError("旧备份中的声线归属或版本与停用清单不一致")
    at = event.disabled_at.timestamp()
    if (
        row[2] > event.revision
        and row[3]
        and connection.execute(
            "SELECT 1 FROM product_audit_events WHERE child_id=? AND resource_id=? AND resource_type='voice_profile' "
            "AND action='voice.enabled' AND result='success' AND server_time>=? AND json_extract(diff,'$.revision')=?",
            (str(event.child_id), voice_id, at, row[2]),
        ).fetchone()
        is not None
    ):
        return
    connection.execute(
        "UPDATE product_voice_profiles SET enabled=0,revision=MAX(revision,?),updated_at=MAX(updated_at,?) "
        "WHERE voice_id=? AND version_id=?",
        (event.revision, at, voice_id, str(event.version_id)),
    )
    connection.execute(
        "DELETE FROM product_voice_guardian_proofs WHERE voice_id=? AND revision<=?",
        (voice_id, event.revision),
    )
