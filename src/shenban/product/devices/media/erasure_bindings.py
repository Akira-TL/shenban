import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID, uuid5

from pydantic import AwareDatetime

from shenban.product.deletion_requests.models import DeviceBindingErasureTarget
from shenban.product.deletion_requests.schema import (
    BINDING_DISPOSITIONS,
    BINDING_DISPOSITIONS_INDEX,
    BINDING_ERASURE_SCOPES,
)
from shenban.product.devices.action_store import in_progress
from shenban.product.devices.media.erasure import BINDINGS, CAPTURES, PLAYBACK_DATA, PLAYBACKS, has_table
from shenban.product.devices.store import BindingRecord, find_binding, save_binding
from shenban.product.errors import ApiModel, ProductError

if TYPE_CHECKING:
    from shenban.product.database import ProductSettings

RELEASES = "erasure_device_releases"
LEDGER_RELEASES = """
CREATE TABLE IF NOT EXISTS erasure.erasure_device_releases (
    event_id TEXT NOT NULL REFERENCES erasure_events(event_id),
    binding_id TEXT NOT NULL,
    release_json TEXT NOT NULL,
    PRIMARY KEY(event_id,binding_id)
)
"""


class VerifiedDeviceRelease(ApiModel):
    target: DeviceBindingErasureTarget
    confirmed_at: AwareDatetime
    resolved_recordings: tuple[UUID, ...] = ()
    resolved_playbacks: tuple[UUID, ...] = ()


def unavailable() -> ProductError:
    return ProductError(409, "DEVICE_RELEASE_UNCONFIRMED", "外设解绑仍待核对凭据清除回执")


def active_binding_ids(conn: sqlite3.Connection, child_id: str) -> tuple[str, ...]:
    if not has_table(conn, BINDINGS):
        return ()
    return tuple(
        row[0]
        for row in conn.execute(
            "SELECT binding_id FROM product_device_bindings WHERE child_id=? AND status<>'unbound' ORDER BY binding_id",
            (child_id,),
        )
    )


def pending_pairing_ids(conn: sqlite3.Connection, child_id: str) -> tuple[str, ...]:
    if not has_table(conn, "product_device_binding_claims"):
        return ()
    return tuple(
        row[0]
        for row in conn.execute(
            "SELECT claim.binding_id FROM product_device_binding_claims claim JOIN product_device_discovery discovery "
            "ON discovery.discovery_id=claim.pairing_id WHERE discovery.child_id=? ORDER BY claim.binding_id",
            (child_id,),
        )
    )


def registered_targets(conn: sqlite3.Connection, job_id: str) -> tuple[DeviceBindingErasureTarget, ...] | None:
    if (
        not has_table(conn, "product_data_deletion_device_scopes")
        or conn.execute("SELECT 1 FROM product_data_deletion_device_scopes WHERE job_id=?", (job_id,)).fetchone()
        is None
    ):
        return None
    return tuple(
        DeviceBindingErasureTarget.model_validate_json(row[0])
        for row in conn.execute(
            "SELECT target_json FROM product_data_deletion_device_bindings WHERE job_id=? ORDER BY binding_id",
            (job_id,),
        )
    )


def unconfirmed_targets(
    conn: sqlite3.Connection, job_id: str
) -> tuple[tuple[DeviceBindingErasureTarget, float | None], ...]:
    return tuple(
        (DeviceBindingErasureTarget.model_validate_json(payload), requested)
        for payload, requested in conn.execute(
            "SELECT target_json,requested_at FROM product_data_deletion_device_bindings "
            "WHERE job_id=? AND released_at IS NULL ORDER BY requested_at NULLS FIRST,binding_id",
            (job_id,),
        )
    )


def pending_bindings(conn: sqlite3.Connection, job_id: str, child_id: str) -> int:
    bindings, pairings = pending_device_counts(conn, job_id, child_id)
    return bindings + pairings


def pending_device_counts(conn: sqlite3.Connection, job_id: str, child_id: str) -> tuple[int, int]:
    from shenban.product.devices.erasure_pairings import pending_pairing_counts

    pending = set(active_binding_ids(conn, child_id))
    if has_table(conn, "product_data_deletion_device_bindings"):
        pending.update(
            row[0]
            for row in conn.execute(
                "SELECT binding_id FROM product_data_deletion_device_bindings WHERE job_id=? AND released_at IS NULL",
                (job_id,),
            )
        )
    unknown, observed = pending_pairing_counts(conn, job_id, child_id)
    return len((pending | observed) - unknown), len(unknown)


def _freeze(conn: sqlite3.Connection, job_id: str, identifier: UUID) -> DeviceBindingErasureTarget:
    record = find_binding(conn, identifier)
    if record is None:
        raise unavailable()
    view = record.view
    operation = in_progress(conn, identifier)
    if operation is not None and operation.view.kind == "unbind" and operation.actor_id == str(view.guardian_id):
        operation_id = operation.view.operation_id
    else:
        operation_id = uuid5(identifier, f"shenban-erasure-unbind:{job_id}")
    return DeviceBindingErasureTarget(
        binding_id=identifier,
        operation_id=operation_id,
        device_id=view.device_id,
        child_id=view.child_id,
        guardian_id=view.guardian_id,
        protocol_version=view.protocol_version,
        binding_revision=view.revision,
    )


def register_device_bindings(
    conn: sqlite3.Connection,
    job_id: str,
    child_id: str,
    frozen: tuple[DeviceBindingErasureTarget, ...] | None = None,
) -> None:
    if not has_table(conn, "product_data_deletion_device_scopes"):
        for statement in (BINDING_ERASURE_SCOPES, BINDING_DISPOSITIONS, BINDING_DISPOSITIONS_INDEX):
            conn.execute(statement)
    existing = registered_targets(conn, job_id)
    if existing is not None:
        if frozen is not None and existing != frozen:
            raise unavailable()
        return
    targets = (
        frozen
        if frozen is not None
        else tuple(_freeze(conn, job_id, UUID(identifier)) for identifier in active_binding_ids(conn, child_id))
    )
    if any(str(target.child_id) != child_id for target in targets):
        raise unavailable()
    conn.execute("INSERT INTO product_data_deletion_device_scopes(job_id) VALUES (?)", (job_id,))
    conn.executemany(
        "INSERT INTO product_data_deletion_device_bindings(binding_id,job_id,target_json) VALUES (?,?,?)",
        ((str(target.binding_id), job_id, target.model_dump_json()) for target in targets),
    )


def matches(record: BindingRecord, target: DeviceBindingErasureTarget) -> bool:
    view = record.view
    return (view.binding_id, view.device_id, view.child_id, view.guardian_id, view.protocol_version) == (
        target.binding_id,
        target.device_id,
        target.child_id,
        target.guardian_id,
        target.protocol_version,
    )


def deactivate(conn: sqlite3.Connection, record: BindingRecord) -> None:
    if record.view.status != "unbound":
        closed = record.view.model_copy(update={"status": "unbound", "revision": record.view.revision + 1})
        save_binding(conn, replace(record, view=closed, telemetry=None, adapter_ref=None), record)


def resolved_media(
    conn: sqlite3.Connection, target: DeviceBindingErasureTarget
) -> tuple[tuple[UUID, ...], tuple[UUID, ...]]:
    recordings: tuple[UUID, ...] = ()
    playbacks: tuple[UUID, ...] = ()
    if has_table(conn, CAPTURES):
        recordings = tuple(
            UUID(row[0])
            for row in conn.execute(
                "SELECT r.capture_id FROM product_device_captures r WHERE r.binding_id=? AND r.child_id=? "
                "AND r.start_at IS NOT NULL AND ((r.state='stopped' AND EXISTS ("
                "SELECT 1 FROM product_device_capture_receipts ack WHERE ack.capture_id=r.capture_id "
                "AND ack.binding_id=r.binding_id AND json_extract(ack.receipt_json,'$.physicalReceipt')=1 "
                "AND json_extract(ack.receipt_json,'$.state')='stopped')) "
                "OR (r.state='rejected' AND json_extract(r.receipt_json,'$.definitelyNotStarted')=1)) "
                "ORDER BY r.capture_id",
                (str(target.binding_id), str(target.child_id)),
            )
        )
    if has_table(conn, PLAYBACKS):
        playbacks = tuple(
            UUID(row[0])
            for row in conn.execute(
                "SELECT d.playback_id FROM product_device_playbacks d WHERE d.binding_id=? AND d.active=0 "
                "AND d.start_dispatched=1 AND d.delivery='confirmed' AND EXISTS ("
                "SELECT 1 FROM product_device_playback_receipts ack "
                "WHERE ack.playback_id=d.playback_id AND ack.binding_id=d.binding_id) ORDER BY d.playback_id",
                (str(target.binding_id),),
            )
        )
    return recordings, playbacks


def save_release(conn: sqlite3.Connection, job_id: str, release: VerifiedDeviceRelease) -> None:
    from shenban.product.recovery.ledger import binding

    identifier = str(release.target.binding_id)
    if binding(conn) is not None:
        conn.execute(LEDGER_RELEASES)
        conn.execute(
            "INSERT INTO erasure.erasure_device_releases(event_id,binding_id,release_json) VALUES (?,?,?)",
            (job_id, identifier, release.model_dump_json()),
        )
    conn.execute(
        "UPDATE product_data_deletion_device_bindings SET released_at=? WHERE job_id=? AND binding_id=?",
        (release.confirmed_at.timestamp(), job_id, identifier),
    )


@contextmanager
def read_device_ledger(conn: sqlite3.Connection, settings: "ProductSettings") -> Iterator[sqlite3.Connection | None]:
    from shenban.product.recovery.ledger import binding, require_separate_file

    local, path = binding(conn), settings.erasure_ledger_path
    if local is None or path is None:
        yield None
        return
    require_separate_file(path, settings.database_path, create=False)
    with closing(sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True)) as ledger:
        ledger.execute("BEGIN")
        lineage = ledger.execute("SELECT lineage FROM erasure_identity WHERE id=1").fetchone()
        if lineage is None or lineage[0] != local[0]:
            raise unavailable()
        yield ledger


def authoritative_releases(
    conn: sqlite3.Connection, settings: "ProductSettings", job_id: str
) -> tuple[VerifiedDeviceRelease, ...]:
    with read_device_ledger(conn, settings) as ledger:
        if ledger is None or not has_table(ledger, RELEASES):
            return ()
        result = []
        for identifier, payload in ledger.execute(
            "SELECT binding_id,release_json FROM erasure_device_releases WHERE event_id=? ORDER BY binding_id",
            (job_id,),
        ):
            release = VerifiedDeviceRelease.model_validate_json(payload)
            if str(release.target.binding_id) != identifier:
                raise unavailable()
            result.append(release)
        return tuple(result)


def _remove_verified_media(conn: sqlite3.Connection, release: VerifiedDeviceRelease) -> None:
    target = release.target
    identifier = str(target.binding_id)
    if release.resolved_recordings and has_table(conn, CAPTURES):
        conn.execute(
            "DELETE FROM product_device_captures WHERE binding_id=? AND child_id=? "
            "AND capture_id IN (SELECT value FROM json_each(?))",
            (identifier, str(target.child_id), json.dumps(tuple(map(str, release.resolved_recordings)))),
        )
    if release.resolved_playbacks and has_table(conn, PLAYBACKS):
        selection = (
            "SELECT playback_id FROM product_device_playbacks WHERE binding_id=? "
            "AND playback_id IN (SELECT value FROM json_each(?))"
        )
        params = (identifier, json.dumps(tuple(map(str, release.resolved_playbacks))))
        for table in PLAYBACK_DATA:
            if has_table(conn, table):
                conn.execute(f"DELETE FROM {table} WHERE playback_id IN ({selection})", params)


def _has_unresolved_media(conn: sqlite3.Connection, binding_id: str) -> bool:
    if (
        has_table(conn, CAPTURES)
        and conn.execute(
            "SELECT 1 FROM product_device_captures WHERE binding_id=? AND start_at IS NOT NULL "
            "AND state NOT IN ('stopped','rejected','cancelled') LIMIT 1",
            (binding_id,),
        ).fetchone()
        is not None
    ):
        return True
    return (
        has_table(conn, PLAYBACKS)
        and conn.execute(
            "SELECT 1 FROM product_device_playbacks WHERE binding_id=? AND active=1 AND start_dispatched=1 LIMIT 1",
            (binding_id,),
        ).fetchone()
        is not None
    )


def restore_device_releases(
    conn: sqlite3.Connection, settings: "ProductSettings", job_id: str, *, legacy: bool = False
) -> None:
    targets = {target.binding_id: target for target in registered_targets(conn, job_id) or ()}
    releases = authoritative_releases(conn, settings, job_id)
    if not releases:
        return
    owner = conn.execute(
        "SELECT child_id,actor_id FROM product_data_deletion_jobs WHERE job_id=?", (job_id,)
    ).fetchone()
    for release in releases:
        target = release.target
        identifier = str(target.binding_id)
        if owner is None or tuple(owner) != (str(target.child_id), str(target.guardian_id)):
            raise unavailable()
        record = find_binding(conn, target.binding_id) if has_table(conn, BINDINGS) else None
        if record is not None and (
            not matches(record, target)
            or (record.view.status != "unbound" and record.view.revision > target.binding_revision)
        ):
            raise unavailable()
        registered = targets.get(target.binding_id)
        if registered != target:
            if not legacy or (registered is None and record is not None and record.view.status != "unbound"):
                raise unavailable()
            if registered is not None:
                rebased = registered.model_copy(
                    update={"operation_id": target.operation_id, "binding_revision": target.binding_revision}
                )
                if rebased != target or registered.binding_revision > target.binding_revision:
                    raise unavailable()
                conn.execute(
                    "UPDATE product_data_deletion_device_bindings SET target_json=? WHERE job_id=? AND binding_id=?",
                    (target.model_dump_json(), job_id, identifier),
                )
        _remove_verified_media(conn, release)
        if _has_unresolved_media(conn, identifier):
            continue
        if record is not None:
            deactivate(conn, record)
        conn.execute(
            "UPDATE product_data_deletion_device_bindings SET released_at=? WHERE job_id=? AND binding_id=?",
            (release.confirmed_at.timestamp(), job_id, identifier),
        )


def purge_device_data(conn: sqlite3.Connection, job_id: str, child_id: str) -> None:
    from shenban.product.devices.erasure_pairings import purge_pairing_progress

    if pending_bindings(conn, job_id, child_id):
        raise unavailable()
    if has_table(conn, "product_device_binding_keys"):
        conn.execute(
            "DELETE FROM product_device_binding_keys WHERE pairing_id IN ("
            "SELECT discovery_id FROM product_device_discovery WHERE child_id=?)",
            (child_id,),
        )
    if has_table(conn, "product_device_discovery"):
        conn.execute("DELETE FROM product_device_discovery WHERE child_id=?", (child_id,))
    if has_table(conn, "product_device_operations"):
        conn.execute(
            "DELETE FROM product_device_operations WHERE binding_id IN ("
            "SELECT binding_id FROM product_device_bindings WHERE child_id=?)",
            (child_id,),
        )
    if has_table(conn, BINDINGS):
        conn.execute("DELETE FROM product_device_bindings WHERE child_id=?", (child_id,))
    purge_pairing_progress(conn, job_id)
    if has_table(conn, "product_data_deletion_device_scopes"):
        conn.execute("DELETE FROM product_data_deletion_device_bindings WHERE job_id=?", (job_id,))
        conn.execute("DELETE FROM product_data_deletion_device_scopes WHERE job_id=?", (job_id,))
