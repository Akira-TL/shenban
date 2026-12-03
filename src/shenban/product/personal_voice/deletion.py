import sqlite3
from contextlib import closing
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from shenban.product.database import Clock, ProductSettings
from shenban.product.deletion_requests.models import VoiceDisposition, VoiceErasureAuthority, VoiceErasureTarget
from shenban.product.deletion_requests.schema import VOICE_DISPOSITIONS
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.identity.store import secret_digest
from shenban.product.personal_voice.gateway import JobReceipt, RevocationReceipt, RevokeModel, VoiceGateway
from shenban.product.personal_voice.models import JobInput, SafetyReceipt, VoiceApproval
from shenban.product.personal_voice.store import query
from shenban.product.recovery.ledger import binding, require_separate_file

LEDGER_DISPOSITIONS = """
CREATE TABLE IF NOT EXISTS erasure.erasure_voice_dispositions (
    event_id TEXT NOT NULL REFERENCES erasure_events(event_id),
    voice_job_id TEXT NOT NULL,
    target_json TEXT NOT NULL,
    receipt_json TEXT NOT NULL,
    PRIMARY KEY(event_id,voice_job_id)
)
"""


class VoiceErasureReceipt(FrozenModel):
    target_digest: str
    kind: Literal["local_only", "cancelled", "revoked"]
    observed_at: AwareDatetime
    model_ref: str | None = Field(default=None, repr=False)


def has_table(connection: sqlite3.Connection, name: str) -> bool:
    return (
        connection.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?", (name,)).fetchone() is not None
    )


def unavailable() -> ProductError:
    return ProductError(503, "VOICE_ERASURE_UNVERIFIED", "个人声线的归属、批准或处置回执暂无法核对")


def authority(approval: VoiceApproval) -> VoiceErasureAuthority:
    return VoiceErasureAuthority(
        approval_ref=approval.approval_ref,
        provider=approval.provider,
        gateway_url=approval.gateway_url,
        disposal_policy_ref=approval.disposal_policy_ref,
        data_origin=approval.data_origin,
    )


def find_targets(
    connection: sqlite3.Connection, child: UUID, *, all_voices: bool, version: UUID | None, recordings: frozenset[str]
) -> tuple[VoiceErasureTarget, ...]:
    if not (all_voices or version is not None or recordings):
        return ()
    result = []
    if has_table(connection, "product_voice_jobs"):
        rows = query(connection).execute(
            "SELECT j.*,p.voice_id,p.version_id,p.result_json,p.child_id AS profile_child_id,"
            "p.consent_id AS profile_consent_id FROM product_voice_jobs j "
            "LEFT JOIN product_voice_profiles p USING(job_id) "
            "WHERE j.child_id=? AND (? IS NULL OR p.version_id=?) ORDER BY j.job_id",
            (str(child), str(version) if version is not None else None, str(version) if version is not None else None),
        )
        for row in rows:
            inputs = JobInput.model_validate_json(row["input_json"])
            if (
                not all_voices
                and version is None
                and not any(str(sample.recording_id) in recordings for sample in inputs.samples)
            ):
                continue
            if inputs.authority.child_id != str(child) or str(inputs.consent_id) != row["consent_id"]:
                raise unavailable()
            proof = SafetyReceipt.model_validate_json(row["result_json"]) if row["result_json"] is not None else None
            if proof is not None and (
                proof.child_id != child
                or proof.consent_id != inputs.consent_id
                or row["profile_child_id"] != str(child)
                or row["profile_consent_id"] != row["consent_id"]
            ):
                raise unavailable()
            result.append(
                VoiceErasureTarget(
                    voice_job_id=row["job_id"],
                    consent_id=inputs.consent_id,
                    voice_id=row["voice_id"],
                    voice_version_id=row["version_id"],
                    model_ref=proof.model_ref if proof is not None else None,
                    contacted=bool(row["contacted"] or row["submitted"] or row["staged"] or proof is not None),
                    authority=authority(inputs.approval),
                )
            )
    if version is not None and not result:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "当前儿童没有该个人声线版本可处置")
    return tuple(result)


def target_digest(target: VoiceErasureTarget) -> str:
    return secret_digest(target.model_dump_json())


def _receipt(
    target: VoiceErasureTarget,
    kind: Literal["local_only", "cancelled", "revoked"],
    now: datetime,
    model_ref: str | None = None,
) -> VoiceErasureReceipt:
    return VoiceErasureReceipt(target_digest=target_digest(target), kind=kind, observed_at=now, model_ref=model_ref)


def _block_version(
    conn: sqlite3.Connection,
    child: str,
    target: VoiceErasureTarget,
    now: datetime,
) -> float:
    if not has_table(conn, "product_voice_jobs"):
        return now.timestamp()
    job = str(target.voice_job_id)
    row = conn.execute(
        "SELECT child_id,consent_id,lease_until,contacted,staged,submitted,input_json "
        "FROM product_voice_jobs WHERE job_id=?",
        (job,),
    ).fetchone()
    if row is not None:
        inputs = JobInput.model_validate_json(row[6])
        if (
            (row[0], row[1]) != (child, str(target.consent_id))
            or inputs.authority.child_id != child
            or str(inputs.consent_id) != row[1]
            or authority(inputs.approval) != target.authority
            or (bool(row[3] or row[4] or row[5]) and not target.contacted)
        ):
            raise unavailable()
    profile = conn.execute(
        "SELECT voice_id,version_id,child_id,consent_id,result_json FROM product_voice_profiles WHERE job_id=?",
        (job,),
    ).fetchone()
    if profile is not None:
        if (
            target.voice_id is None
            or target.voice_version_id is None
            or profile[:4]
            != (
                str(target.voice_id),
                str(target.voice_version_id),
                child,
                str(target.consent_id),
            )
        ):
            raise unavailable()
        if row is not None and SafetyReceipt.model_validate_json(profile[4]).model_ref != target.model_ref:
            raise unavailable()
        conn.execute("DELETE FROM product_voice_guardian_proofs WHERE voice_id=?", (profile[0],))
        conn.execute(
            "DELETE FROM product_voice_selections WHERE child_id=? AND voice_id=? AND version_id=?",
            (child, profile[0], profile[1]),
        )
        conn.execute(
            "DELETE FROM product_outbox WHERE child_id=? AND resource_id=? AND event_type='voice.ready'",
            (child, profile[0]),
        )
        conn.execute(
            "UPDATE product_voice_profiles SET enabled=0,"
            "revocation_state=CASE WHEN revocation_state='revoked' THEN 'revoked' ELSE 'pending' END,"
            "disposition_after=NULL,result_json='{}',revision=revision+1,updated_at=? WHERE job_id=?",
            (now.timestamp(), job),
        )
    conn.execute("DELETE FROM product_voice_jobs WHERE job_id=?", (job,))
    return max(now.timestamp(), float(row[2])) if row is not None and row[2] is not None else now.timestamp()


def register(
    connection: sqlite3.Connection, job_id: str, child: UUID, targets: tuple[VoiceErasureTarget, ...], now: datetime
) -> None:
    if not targets:
        return
    connection.execute(VOICE_DISPOSITIONS)
    for target in targets:
        voice_job_id = str(target.voice_job_id)
        previous = connection.execute(
            "SELECT target_json FROM product_data_deletion_voices WHERE job_id=? AND voice_job_id=?",
            (job_id, voice_job_id),
        ).fetchone()
        if previous is not None:
            if VoiceErasureTarget.model_validate_json(previous[0]) != target:
                raise unavailable()
            continue
        available_at = _block_version(connection, str(child), target, now)
        receipt = None if target.contacted else _receipt(target, "local_only", now).model_dump_json()
        connection.execute(
            "INSERT INTO product_data_deletion_voices VALUES (?,?,?,?,?)",
            (job_id, voice_job_id, target.model_dump_json(), available_at, receipt),
        )


def finish_remote(child: UUID, target: VoiceErasureTarget, clock: Clock) -> VoiceErasureReceipt | None:
    gateway = VoiceGateway.configured()
    if gateway is None or authority(gateway.approval) != target.authority:
        return None
    model_ref = target.model_ref
    if model_ref is None:
        request = gateway.ref(target.voice_job_id)
        status = gateway.call("jobs/cancel", request, JobReceipt)
        if status.status == "cancelled" and status.safety is None:
            return _receipt(target, "cancelled", clock())
        if status.status not in ("cancelled", "failed", "succeeded") or status.safety is None:
            return None
        if status.safety.child_id != child or status.safety.consent_id != target.consent_id:
            raise unavailable()
        model_ref = status.safety.model_ref
    revoke = RevokeModel(
        job_id=target.voice_job_id,
        approval_ref=target.authority.approval_ref,
        model_ref=model_ref,
        disposal_policy_ref=target.authority.disposal_policy_ref,
    )
    proof = gateway.call("voices/revoke", revoke, RevocationReceipt)
    if proof.status != "revoked" or proof.model_ref != model_ref:
        return None
    return _receipt(target, "revoked", clock(), model_ref)


def _matching(target: VoiceErasureTarget, receipt: VoiceErasureReceipt) -> bool:
    if receipt.target_digest != target_digest(target):
        return False
    if not target.contacted:
        return receipt.kind == "local_only" and receipt.model_ref is None
    if receipt.kind == "cancelled":
        return target.model_ref is None and receipt.model_ref is None
    return (
        receipt.kind == "revoked"
        and receipt.model_ref is not None
        and (target.model_ref is None or target.model_ref == receipt.model_ref)
    )


def save_receipt(
    connection: sqlite3.Connection,
    job_id: str,
    target: VoiceErasureTarget,
    receipt: VoiceErasureReceipt,
    *,
    persist_to_ledger: bool,
) -> bool:
    if not _matching(target, receipt):
        raise unavailable()
    voice_job_id, serialized = str(target.voice_job_id), receipt.model_dump_json()
    change = connection.execute(
        "UPDATE product_data_deletion_voices SET receipt_json=? WHERE job_id=? AND voice_job_id=? "
        "AND target_json=? AND receipt_json IS NULL",
        (serialized, job_id, voice_job_id, target.model_dump_json()),
    )
    if not change.rowcount:
        return False
    if persist_to_ledger:
        connection.execute(LEDGER_DISPOSITIONS)
        connection.execute(
            "INSERT INTO erasure.erasure_voice_dispositions VALUES (?,?,?,?)",
            (job_id, voice_job_id, target.model_dump_json(), serialized),
        )
    if target.voice_version_id is not None and has_table(connection, "product_voice_profiles"):
        connection.execute(
            "UPDATE product_voice_profiles SET revocation_state='revoked',enabled=0,revision=revision+1,updated_at=? "
            "WHERE job_id=? AND version_id=? AND revocation_state='pending'",
            (receipt.observed_at.timestamp(), voice_job_id, str(target.voice_version_id)),
        )
    return True


def authoritative_receipts(
    conn: sqlite3.Connection, settings: ProductSettings, job_id: str
) -> tuple[tuple[VoiceErasureTarget, VoiceErasureReceipt], ...]:
    path = settings.erasure_ledger_path
    local = binding(conn)
    if path is None or local is None:
        return ()
    require_separate_file(path, settings.database_path, create=False)
    with closing(sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True)) as ledger:
        ledger.execute("BEGIN")
        lineage = ledger.execute("SELECT lineage FROM erasure_identity WHERE id=1").fetchone()
        if lineage is None or lineage[0] != local[0]:
            raise unavailable()
        if not has_table(ledger, "erasure_voice_dispositions"):
            return ()
        rows = ledger.execute(
            "SELECT target_json,receipt_json FROM erasure_voice_dispositions WHERE event_id=? ORDER BY voice_job_id",
            (job_id,),
        )
        proofs = tuple(
            (VoiceErasureTarget.model_validate_json(target), VoiceErasureReceipt.model_validate_json(receipt))
            for target, receipt in rows
        )
    if any(not _matching(target, receipt) for target, receipt in proofs):
        raise unavailable()
    return proofs


def disposition(connection: sqlite3.Connection, job_id: str) -> VoiceDisposition | None:
    if not has_table(connection, "product_data_deletion_voices"):
        return None
    row = connection.execute(
        "SELECT count(*),count(*) FILTER (WHERE receipt_json IS NULL),"
        "count(*) FILTER (WHERE json_extract(receipt_json,'$.kind')='local_only'),"
        "count(*) FILTER (WHERE json_extract(receipt_json,'$.kind')='cancelled'),"
        "count(*) FILTER (WHERE json_extract(receipt_json,'$.kind')='revoked') "
        "FROM product_data_deletion_voices WHERE job_id=?",
        (job_id,),
    ).fetchone()
    if not row[0]:
        return None
    jobs, pending, local, cancelled, revoked = row
    return VoiceDisposition(
        jobs=jobs,
        local_dispositions=local,
        confirmed_cancellations=cancelled,
        confirmed_model_revocations=revoked,
        pending_gateway=pending,
    )


def whole_child_cleanup(connection: sqlite3.Connection, child: str) -> None:
    for table in ("product_voice_reuse_operations", "product_voice_sample_reuses"):
        if has_table(connection, table):
            connection.execute(f"DELETE FROM {table} WHERE child_id=?", (child,))
    if not has_table(connection, "product_voice_profiles"):
        return
    if connection.execute("SELECT 1 FROM product_voice_jobs WHERE child_id=? LIMIT 1", (child,)).fetchone() is not None:
        raise unavailable()
    connection.execute(
        "DELETE FROM product_voice_job_operations WHERE job_id IN (SELECT voice_job_id "
        "FROM product_data_deletion_voices d JOIN product_data_deletion_jobs j USING(job_id) WHERE j.child_id=?)",
        (child,),
    )
    connection.execute("DELETE FROM product_voice_selections WHERE child_id=?", (child,))
    connection.execute("DELETE FROM product_voice_profiles WHERE child_id=?", (child,))
