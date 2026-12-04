import sqlite3
from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID, uuid5

from pydantic import AwareDatetime

from shenban.product.database import ProductSettings
from shenban.product.deletion_requests.models import DevicePairingErasureTarget
from shenban.product.deletion_requests.schema import (
    PAIRING_DISPOSITIONS,
    PAIRING_DISPOSITIONS_INDEX,
    PAIRING_ERASURE_SCOPES,
)
from shenban.product.devices.media.erasure import has_table
from shenban.product.devices.media.erasure_bindings import (
    matches,
    pending_pairing_ids,
    read_device_ledger,
    registered_targets,
    unavailable,
)
from shenban.product.devices.models import Candidate, PairingView
from shenban.product.devices.store import find_binding
from shenban.product.errors import ApiModel

PAIRINGS = "product_data_deletion_device_pairings"
SCOPES = "product_data_deletion_device_pairing_scopes"
LEDGER_PAIRINGS = "erasure_device_pairings"
LEDGER_SCHEMA = """
CREATE TABLE IF NOT EXISTS erasure.erasure_device_pairings (
    event_id TEXT NOT NULL REFERENCES erasure_events(event_id),
    pairing_id TEXT NOT NULL,
    disposition_json TEXT NOT NULL,
    PRIMARY KEY(event_id,pairing_id)
);
"""


class VerifiedPairingDisposition(ApiModel):
    target: DevicePairingErasureTarget
    outcome: Literal["rejected", "released"]
    confirmed_at: AwareDatetime


@dataclass(frozen=True)
class PairingProgress:
    target: DevicePairingErasureTarget
    requested: bool
    adapter_ref: str | None = field(repr=False)


def _claims(conn: sqlite3.Connection, child_id: str) -> tuple[sqlite3.Row, ...]:
    if not has_table(conn, "product_device_binding_claims"):
        return ()
    cursor = conn.cursor()
    cursor.row_factory = sqlite3.Row
    return tuple(
        cursor.execute(
            "SELECT c.device_id,c.binding_id,c.pairing_id,d.actor_id,d.child_id,d.parent_id,d.created_at,"
            "d.candidate_json,d.view_json FROM product_device_binding_claims c "
            "JOIN product_device_discovery d ON d.discovery_id=c.pairing_id AND d.kind='pair' "
            "JOIN product_device_discovery scan ON scan.discovery_id=d.parent_id AND scan.kind='scan' "
            "AND scan.child_id=d.child_id AND scan.actor_id=d.actor_id "
            "WHERE d.child_id=? ORDER BY c.pairing_id",
            (child_id,),
        )
    )


def _pairing_target(conn: sqlite3.Connection, job_id: str, row: sqlite3.Row) -> DevicePairingErasureTarget | None:
    try:
        candidate = Candidate.model_validate_json(row["candidate_json"])
        view = PairingView.model_validate_json(row["view_json"])
        identifier = UUID(row["binding_id"])
    except ValueError:
        return None
    if (
        (str(view.pairing_id), str(view.device_id)) != (row["pairing_id"], row["device_id"])
        or candidate.device_id != view.device_id
        or view.physical_confirmation_at is None
        or not row["created_at"] <= view.physical_confirmation_at.timestamp() < view.expires_at.timestamp()
    ):
        return None
    original = next((item for item in registered_targets(conn, job_id) or () if item.binding_id == identifier), None)
    record = find_binding(conn, identifier)
    if record is not None and (
        original is None or not matches(record, original) or record.view.revision != original.binding_revision
    ):
        return None
    if original is not None and (str(original.guardian_id), original.device_id, original.protocol_version) != (
        row["actor_id"],
        view.device_id,
        candidate.protocol_version,
    ):
        return None
    return DevicePairingErasureTarget(
        pairing_id=view.pairing_id,
        scan_id=row["parent_id"],
        binding_id=identifier,
        operation_id=original.operation_id if original else uuid5(identifier, f"shenban-erasure-pairing:{job_id}"),
        child_id=row["child_id"],
        guardian_id=row["actor_id"],
        device_id=view.device_id,
        protocol_version=candidate.protocol_version,
        model_id=candidate.model_id,
        identifier_suffix=candidate.identifier_suffix,
        physically_confirmed_at=view.physical_confirmation_at,
        expires_at=view.expires_at,
        original_binding=original,
    )


def claim_candidate(conn: sqlite3.Connection, target: DevicePairingErasureTarget) -> Candidate | None:
    row = next(
        (item for item in _claims(conn, str(target.child_id)) if item["pairing_id"] == str(target.pairing_id)),
        None,
    )
    if row is None or (row["binding_id"], row["parent_id"], row["actor_id"], row["device_id"]) != (
        str(target.binding_id),
        str(target.scan_id),
        str(target.guardian_id),
        str(target.device_id),
    ):
        return None
    try:
        view = PairingView.model_validate_json(row["view_json"])
        candidate = Candidate.model_validate_json(row["candidate_json"])
    except ValueError:
        return None
    if (view.pairing_id, view.device_id, view.physical_confirmation_at, view.expires_at) != (
        target.pairing_id,
        target.device_id,
        target.physically_confirmed_at,
        target.expires_at,
    ) or (candidate.device_id, candidate.protocol_version, candidate.model_id, candidate.identifier_suffix) != (
        target.device_id,
        target.protocol_version,
        target.model_id,
        target.identifier_suffix,
    ):
        return None
    return candidate


def registered_pairings(conn: sqlite3.Connection, job_id: str) -> tuple[DevicePairingErasureTarget, ...] | None:
    if (
        not has_table(conn, SCOPES)
        or conn.execute(
            "SELECT 1 FROM product_data_deletion_device_pairing_scopes WHERE job_id=?", (job_id,)
        ).fetchone()
        is None
    ):
        return None
    return tuple(
        DevicePairingErasureTarget.model_validate_json(row[0])
        for row in conn.execute(
            "SELECT target_json FROM product_data_deletion_device_pairings WHERE job_id=? ORDER BY pairing_id",
            (job_id,),
        )
    )


def register_device_pairings(
    conn: sqlite3.Connection,
    job_id: str,
    child_id: str,
    frozen: tuple[DevicePairingErasureTarget, ...] | None = None,
) -> None:
    if not has_table(conn, SCOPES):
        for statement in (PAIRING_ERASURE_SCOPES, PAIRING_DISPOSITIONS, PAIRING_DISPOSITIONS_INDEX):
            conn.execute(statement)
    existing = registered_pairings(conn, job_id)
    if existing is not None:
        if frozen is not None and frozen != existing:
            raise unavailable()
        return
    targets = (
        frozen
        if frozen is not None
        else tuple(
            target for row in _claims(conn, child_id) if (target := _pairing_target(conn, job_id, row)) is not None
        )
    )
    if any(str(target.child_id) != child_id for target in targets):
        raise unavailable()
    conn.execute("INSERT INTO product_data_deletion_device_pairing_scopes(job_id) VALUES (?)", (job_id,))
    conn.executemany(
        "INSERT INTO product_data_deletion_device_pairings(pairing_id,job_id,binding_id,target_json) VALUES (?,?,?,?)",
        ((str(target.pairing_id), job_id, str(target.binding_id), target.model_dump_json()) for target in targets),
    )


def pending_pairing_counts(conn: sqlite3.Connection, job_id: str, child_id: str) -> tuple[set[str], set[str]]:
    unknown = set(pending_pairing_ids(conn, child_id))
    issued: set[str] = set()
    if has_table(conn, PAIRINGS):
        for binding_id, issued_ref in conn.execute(
            "SELECT binding_id,adapter_ref IS NOT NULL FROM product_data_deletion_device_pairings "
            "WHERE job_id=? AND resolved_at IS NULL",
            (job_id,),
        ):
            if issued_ref:
                issued.add(binding_id)
                unknown.discard(binding_id)
            else:
                unknown.add(binding_id)
    return unknown, issued


def pending_pairings(conn: sqlite3.Connection, job_id: str) -> tuple[PairingProgress, ...]:
    return tuple(
        PairingProgress(DevicePairingErasureTarget.model_validate_json(payload), requested is not None, adapter_ref)
        for payload, requested, adapter_ref in conn.execute(
            "SELECT target_json,requested_at,adapter_ref FROM product_data_deletion_device_pairings "
            "WHERE job_id=? AND resolved_at IS NULL ORDER BY checked_at NULLS FIRST,pairing_id",
            (job_id,),
        )
    )


def _finish(conn: sqlite3.Connection, job_id: str, proof: VerifiedPairingDisposition) -> None:
    target = proof.target
    if has_table(conn, "product_device_binding_claims"):
        conn.execute(
            "DELETE FROM product_device_binding_claims WHERE pairing_id=? AND binding_id=? AND device_id=? "
            "AND EXISTS (SELECT 1 FROM product_device_discovery "
            "WHERE discovery_id=? AND kind='pair' AND child_id=? AND actor_id=?)",
            (
                str(target.pairing_id),
                str(target.binding_id),
                str(target.device_id),
                str(target.pairing_id),
                str(target.child_id),
                str(target.guardian_id),
            ),
        )
    conn.execute(
        "UPDATE product_data_deletion_device_pairings SET resolved_at=?,adapter_ref=NULL "
        "WHERE job_id=? AND pairing_id=?",
        (proof.confirmed_at.timestamp(), job_id, str(target.pairing_id)),
    )


def save_pairing_disposition(conn: sqlite3.Connection, job_id: str, proof: VerifiedPairingDisposition) -> None:
    from shenban.product.recovery.ledger import binding

    if binding(conn) is not None:
        conn.execute(LEDGER_SCHEMA)
        conn.execute(
            "INSERT INTO erasure.erasure_device_pairings(event_id,pairing_id,disposition_json) VALUES (?,?,?)",
            (job_id, str(proof.target.pairing_id), proof.model_dump_json()),
        )
    _finish(conn, job_id, proof)


def restore_pairing_dispositions(
    conn: sqlite3.Connection, settings: ProductSettings, job_id: str, *, legacy: bool = False
) -> None:
    with read_device_ledger(conn, settings) as ledger:
        if ledger is None or not has_table(ledger, LEDGER_PAIRINGS):
            return
        selected = {item.pairing_id: item for item in registered_pairings(conn, job_id) or ()}
        owner = conn.execute(
            "SELECT child_id,actor_id FROM product_data_deletion_jobs WHERE job_id=?", (job_id,)
        ).fetchone()
        for identifier, payload in ledger.execute(
            "SELECT pairing_id,disposition_json FROM erasure_device_pairings WHERE event_id=? ORDER BY pairing_id",
            (job_id,),
        ):
            proof = VerifiedPairingDisposition.model_validate_json(payload)
            target = proof.target
            if (
                str(target.pairing_id) != identifier
                or owner is None
                or tuple(owner) != (str(target.child_id), str(target.guardian_id))
            ):
                raise unavailable()
            actual = selected.get(target.pairing_id)
            if actual != target:
                if not legacy:
                    raise unavailable()
                if actual is None and str(target.binding_id) not in pending_pairing_ids(conn, str(target.child_id)):
                    continue
                if claim_candidate(conn, target) is None:
                    raise unavailable()
            _finish(conn, job_id, proof)


def purge_pairing_progress(conn: sqlite3.Connection, job_id: str) -> None:
    if has_table(conn, SCOPES):
        conn.execute("DELETE FROM product_data_deletion_device_pairings WHERE job_id=?", (job_id,))
        conn.execute("DELETE FROM product_data_deletion_device_pairing_scopes WHERE job_id=?", (job_id,))
