from dataclasses import dataclass

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.deletion_requests import repository, voice
from shenban.product.deletion_requests.media import child_origin
from shenban.product.deletion_requests.models import DeviceBindingErasureTarget, PreviewRequest
from shenban.product.devices.action_store import in_progress
from shenban.product.devices.adapter import DeviceAdapter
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
from shenban.product.devices.store import BindingRecord, audit_device, binding_claimed, find_binding
from shenban.product.errors import ProductError
from shenban.product.recovery.ledger import deletion_transaction


@dataclass(frozen=True)
class DeviceReleaseWork:
    target: DeviceBindingErasureTarget
    record: BindingRecord
    retry: bool


class ErasureBindingWorker:
    def __init__(self, access: ProductAccess, adapter: DeviceAdapter) -> None:
        self.access, self.adapter = access, adapter

    def reserve(self, job_id: str) -> DeviceReleaseWork | None:
        with connect(self.access.settings) as conn:
            conn.execute("BEGIN IMMEDIATE")
            job = repository.by_id(conn, job_id)
            if job is None or job["status"] != "queued":
                return None
            scope = PreviewRequest.model_validate_json(job["scope_json"])
            child_id = job["child_id"]
            if not scope.whole_child or str(scope.child_id) != child_id:
                return None
            if child_origin(conn, child_id) == "synthetic" and not self.adapter.config.allow_synthetic:
                return None
            device_media = pending_captures(conn, child_id) or pending_playbacks(conn, job_id, child_id)
            if device_media:
                return None
            now = self.access.clock()
            voice.require_owner(self.access, conn, job, now)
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
                try:
                    self.adapter.protocol(record.view, now)
                except ProductError:
                    continue
                conn.execute(
                    "UPDATE product_data_deletion_device_bindings SET requested_at=COALESCE(requested_at,?) "
                    "WHERE job_id=? AND binding_id=?",
                    (now.timestamp(), job_id, str(target.binding_id)),
                )
                return DeviceReleaseWork(target, record, bool(same_release or requested_at is not None))
            return None

    def advance(self, job_id: str) -> bool:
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
