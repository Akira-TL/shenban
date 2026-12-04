import sqlite3
from dataclasses import dataclass
from typing import Literal

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.deletion_requests import repository, voice
from shenban.product.deletion_requests.media import child_origin
from shenban.product.deletion_requests.models import DeviceBindingErasureTarget, PreviewRequest
from shenban.product.devices.action_store import in_progress
from shenban.product.devices.adapter import BindRequest, DeviceAdapter, DeviceTarget
from shenban.product.devices.erasure_pairings import (
    PairingProgress,
    VerifiedPairingDisposition,
    claim_candidate,
    pending_pairings,
    register_device_pairings,
    save_pairing_disposition,
)
from shenban.product.devices.media.erasure import pending_captures, pending_playbacks
from shenban.product.devices.media.erasure_bindings import (
    VerifiedDeviceRelease,
    deactivate,
    matches,
    register_device_bindings,
    resolved_media,
    save_release,
    unconfirmed_targets,
)
from shenban.product.devices.media.erasure_release import request_release
from shenban.product.devices.media.erasure_pairing import observe_erasure_pairing
from shenban.product.devices.models import Candidate
from shenban.product.devices.store import BindingRecord, audit_device, binding_claimed, find_binding
from shenban.product.errors import ProductError
from shenban.product.recovery.ledger import deletion_transaction


@dataclass(frozen=True)
class DeviceReleaseWork:
    target: DeviceBindingErasureTarget
    record: BindingRecord
    retry: bool


@dataclass(frozen=True)
class PairingReleaseWork:
    progress: PairingProgress
    candidate: Candidate


class ErasureBindingWorker:
    def __init__(self, access: ProductAccess, adapter: DeviceAdapter) -> None:
        self.access, self.adapter = access, adapter

    def eligible_job(self, conn: sqlite3.Connection, job_id: str) -> sqlite3.Row | None:
        job = repository.by_id(conn, job_id)
        if job is None or job["status"] != "queued":
            return None
        scope = PreviewRequest.model_validate_json(job["scope_json"])
        child_id = job["child_id"]
        if not scope.whole_child or str(scope.child_id) != child_id:
            return None
        if child_origin(conn, child_id) == "synthetic" and not self.adapter.config.allow_synthetic:
            return None
        if pending_captures(conn, child_id) or pending_playbacks(conn, job_id, child_id):
            return None
        voice.require_owner(self.access, conn, job, self.access.clock())
        return job

    def reserve(self, job_id: str) -> DeviceReleaseWork | None:
        with connect(self.access.settings) as conn:
            conn.execute("BEGIN IMMEDIATE")
            job = self.eligible_job(conn, job_id)
            if job is None:
                return None
            now = self.access.clock()
            child_id = job["child_id"]
            register_device_bindings(conn, job_id, child_id)
            for target, requested_at in unconfirmed_targets(conn, job_id):
                record = find_binding(conn, target.binding_id)
                if (
                    record is None
                    or not matches(record, target)
                    or record.view.revision != target.binding_revision
                    or record.view.status not in ("bound", "unbinding")
                    or record.adapter_ref is None
                    or str(target.guardian_id) != job["actor_id"]
                    or binding_claimed(conn, target.device_id)
                ):
                    continue
                active = in_progress(conn, target.binding_id)
                same_release = active is not None and (active.view.kind, active.view.operation_id, active.actor_id) == (
                    "unbind",
                    target.operation_id,
                    job["actor_id"],
                )
                if active is not None and not same_release:
                    continue
                if active is not None and active.details.unbind_lease_until is not None:
                    if now < active.details.unbind_lease_until:
                        continue
                try:
                    self.adapter.protocol(record.view, now)
                except ProductError:
                    continue
                conn.execute(
                    "UPDATE product_data_deletion_device_bindings SET requested_at=? WHERE job_id=? AND binding_id=?",
                    (now.timestamp(), job_id, str(target.binding_id)),
                )
                return DeviceReleaseWork(target, record, bool(same_release or requested_at is not None))
            return None

    def reserve_pairing(self, job_id: str) -> PairingReleaseWork | None:
        with connect(self.access.settings) as conn:
            conn.execute("BEGIN IMMEDIATE")
            job = self.eligible_job(conn, job_id)
            if job is None:
                return None
            child = job["child_id"]
            register_device_bindings(conn, job_id, child)
            register_device_pairings(conn, job_id, child)
            now = self.access.clock()
            for progress in pending_pairings(conn, job_id):
                target = progress.target
                if (str(target.child_id), str(target.guardian_id)) != (child, job["actor_id"]):
                    continue
                candidate = claim_candidate(conn, target)
                if candidate is None:
                    continue
                original = target.original_binding
                record = find_binding(conn, target.binding_id)
                if original is None and record is not None:
                    continue
                if original is not None and (
                    record is None
                    or not matches(record, original)
                    or record.view.revision != original.binding_revision
                    or in_progress(conn, target.binding_id) is not None
                ):
                    continue
                try:
                    self.adapter.protocol(candidate, now)
                except ProductError:
                    continue
                conn.execute(
                    "UPDATE product_data_deletion_device_pairings SET checked_at=?,"
                    "requested_at=CASE WHEN adapter_ref IS NULL THEN requested_at ELSE COALESCE(requested_at,?) END "
                    "WHERE job_id=? AND pairing_id=?",
                    (now.timestamp(), now.timestamp(), job_id, str(target.pairing_id)),
                )
                return PairingReleaseWork(progress, candidate)
            return None

    def current_pairing(self, conn: sqlite3.Connection, job_id: str, work: PairingReleaseWork) -> sqlite3.Row | None:
        job = repository.by_id(conn, job_id)
        target = work.progress.target
        if (
            job is None
            or job["status"] != "queued"
            or (job["child_id"], job["actor_id"]) != (str(target.child_id), str(target.guardian_id))
            or pending_captures(conn, job["child_id"])
            or pending_playbacks(conn, job_id, job["child_id"])
            or claim_candidate(conn, target) != work.candidate
            or not any(
                item.target == target and item.adapter_ref == work.progress.adapter_ref
                for item in pending_pairings(conn, job_id)
            )
        ):
            return None
        return job

    def advance_pairing(self, job_id: str) -> bool:
        work = self.reserve_pairing(job_id)
        if work is None:
            return False
        target, adapter_ref = work.progress.target, work.progress.adapter_ref
        if adapter_ref is None:
            request = BindRequest(
                scan_id=target.scan_id,
                pairing_id=target.pairing_id,
                device_id=target.device_id,
                protocol_version=target.protocol_version,
                expires_at=target.expires_at,
                binding_id=target.binding_id,
            )
            reply = observe_erasure_pairing(
                self.adapter, request, work.candidate, target.physically_confirmed_at, self.access.clock
            )
            if reply is None:
                return False
            if reply.status == "rejected":
                return self.finish_pairing(job_id, work, "rejected")
            if reply.receipt is None:
                return False
            with connect(self.access.settings) as conn:
                conn.execute("BEGIN IMMEDIATE")
                if self.current_pairing(conn, job_id, work) is None:
                    return False
                conn.execute(
                    "UPDATE product_data_deletion_device_pairings SET adapter_ref=? WHERE job_id=? AND pairing_id=?",
                    (reply.receipt.adapter_ref, job_id, str(target.pairing_id)),
                )
                return True
        remote = DeviceTarget(
            binding_id=target.binding_id,
            device_id=target.device_id,
            protocol_version=target.protocol_version,
            adapter_ref=adapter_ref,
        )
        confirmed = request_release(
            self.adapter, remote, target.operation_id, self.access.clock, retry=work.progress.requested
        )
        return confirmed is not None and self.finish_pairing(job_id, work, "released")

    def finish_pairing(self, job_id: str, work: PairingReleaseWork, outcome: Literal["rejected", "released"]) -> bool:
        target = work.progress.target
        with deletion_transaction(self.access.settings, unavailable_message="暂时无法保存配对处置回执") as conn:
            conn.execute("PRAGMA secure_delete=ON")
            job = self.current_pairing(conn, job_id, work)
            if job is None:
                return False
            now = self.access.clock()
            original = target.original_binding
            if outcome == "released" and original is not None:
                record = find_binding(conn, original.binding_id)
                if record is None or not matches(record, original) or record.view.revision != original.binding_revision:
                    return False
                recordings, playbacks = resolved_media(conn, original)
                deactivate(conn, record)
                save_release(
                    conn,
                    job_id,
                    VerifiedDeviceRelease(
                        target=original, confirmed_at=now, resolved_recordings=recordings, resolved_playbacks=playbacks
                    ),
                )
            save_pairing_disposition(
                conn, job_id, VerifiedPairingDisposition(target=target, outcome=outcome, confirmed_at=now)
            )
            audit_device(
                conn,
                job["actor_id"],
                target.child_id,
                target.pairing_id,
                f"device.pairing_{outcome}_after_erasure",
                job["revision"] + 1,
                ("status",),
                job_id,
                now,
            )
            conn.execute(
                "UPDATE product_data_deletion_jobs SET revision=revision+1,updated_at=? WHERE job_id=?",
                (now.timestamp(), job_id),
            )
            return True

    def advance(self, job_id: str) -> bool:
        if self.advance_pairing(job_id):
            return True
        work = self.reserve(job_id)
        if work is None:
            return False
        target = work.target
        reply = request_release(
            self.adapter, work.record.target(), target.operation_id, self.access.clock, retry=work.retry
        )
        if reply is None:
            return False
        with deletion_transaction(self.access.settings, unavailable_message="暂时无法保存设备解绑回执") as conn:
            job = repository.by_id(conn, job_id)
            current = find_binding(conn, target.binding_id)
            if (
                job is None
                or job["status"] != "queued"
                or job["child_id"] != str(target.child_id)
                or job["actor_id"] != str(target.guardian_id)
                or current is None
                or current.view != work.record.view
                or current.adapter_ref != work.record.adapter_ref
                or not any(item == target for item, _ in unconfirmed_targets(conn, job_id))
                or pending_captures(conn, job["child_id"])
                or pending_playbacks(conn, job_id, job["child_id"])
            ):
                return False
            now = self.access.clock()
            recordings, playbacks = resolved_media(conn, target)
            receipt = VerifiedDeviceRelease(
                target=target, confirmed_at=now, resolved_recordings=recordings, resolved_playbacks=playbacks
            )
            deactivate(conn, current)
            save_release(conn, job_id, receipt)
            audit_device(
                conn,
                job["actor_id"],
                target.child_id,
                target.binding_id,
                "device.release_after_erasure",
                current.view.revision + 1,
                ("status",),
                job_id,
                now,
            )
            conn.execute(
                "UPDATE product_data_deletion_jobs SET revision=revision+1,updated_at=? WHERE job_id=?",
                (now.timestamp(), job_id),
            )
            return True
