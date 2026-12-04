import base64
import binascii
from dataclasses import dataclass
from uuid import UUID

from shenban.product.devices.action_store import in_progress
from shenban.product.devices.media import recording_store as store
from shenban.product.devices.media.recording_contract import RecordingTarget, WavChunk, WavChunkRequest, WavManifest
from shenban.product.devices.media.recording_service import DeviceRecordings, unconfirmed
from shenban.product.devices.store import transaction
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.recording_uploads.authority import request_binding
from shenban.product.recording_uploads.codec import decode
from shenban.product.recording_uploads.models import ReserveUpload


@dataclass(frozen=True)
class AudioSource:
    target: RecordingTarget
    manifest: WavManifest
    receipt_id: UUID
    max_chunk_bytes: int
    consent_id: UUID

    def request(self, child_id: UUID) -> ReserveUpload:
        return ReserveUpload(
            child_id=child_id,
            consent_id=self.consent_id,
            purpose="service",
            mime=self.manifest.mime,
            byte_size=self.manifest.byte_size,
            expected_duration_ms=self.manifest.duration_ms,
            sha256=self.manifest.sha256,
        )


class RecordedAudio:
    def __init__(self, capture: DeviceRecordings) -> None:
        self.capture = capture
        self.access = capture.access

    def source(self, session: ActiveSession, capture_id: UUID, expected_revision: int) -> tuple[UUID, AudioSource]:
        with transaction(self.access.settings) as conn:
            row, record = self.capture.owned(conn, session, capture_id)
            self.capture.original(conn, session, row)
            operation = in_progress(conn, record.view.binding_id)
            if operation is not None and operation.view.kind == "unbind":
                raise ProductError(409, "DEVICE_OPERATION_IN_PROGRESS", "已受理外设解绑，录音暂无法从该设备提交。")
            if row["revision"] != expected_revision:
                raise ProductError(
                    409, "REVISION_CONFLICT", "录音状态已变化，请核对原停录回执", current_revision=row["revision"]
                )
            receipt = store.saved_receipt(row)
            if (
                row["state"] != "stopped"
                or row["discarded"]
                or receipt is None
                or not receipt.physical_receipt
                or receipt.receipt_id is None
                or receipt.audio is None
                or row["max_chunk_bytes"] is None
            ):
                raise ProductError(409, "DEVICE_AUDIO_UNAVAILABLE", "当前没有可提交的外设录音")
            if receipt.audio.expires_at <= self.access.clock():
                raise ProductError(410, "RESOURCE_EXPIRED", "外设录音已超过允许的临时留存时间")
            scope = request_binding(conn, self.access, session, row["child_id"], "service")
            consent = next(item.consent_id for item in scope.consent_bindings if item.purpose == "service")
            return UUID(row["child_id"]), AudioSource(
                self.capture.target(record, row["device_revision"]),
                receipt.audio,
                receipt.receipt_id,
                row["max_chunk_bytes"],
                UUID(consent),
            )

    def read(
        self,
        session: ActiveSession,
        capture_id: UUID,
        expected_revision: int,
        receipt_id: UUID,
    ) -> tuple[bytes, WavManifest]:
        child_id, source = self.source(session, capture_id, expected_revision)
        if source.receipt_id != receipt_id:
            raise unconfirmed()
        payload = bytearray()
        for offset in range(0, source.manifest.byte_size, source.max_chunk_bytes):
            if self.source(session, capture_id, expected_revision) != (child_id, source):
                raise unconfirmed()
            length = min(source.max_chunk_bytes, source.manifest.byte_size - offset)
            request = WavChunkRequest(
                **source.target.model_dump(),
                capture_id=capture_id,
                stopped_receipt_id=receipt_id,
                sha256=source.manifest.sha256,
                offset=offset,
                length=length,
            )
            chunk = self.capture.adapter.call("media/recording/chunk", request, WavChunk, self.access.clock())
            if not chunk.matches(source.target) or (
                chunk.binding_revision,
                chunk.capture_id,
                chunk.stopped_receipt_id,
                chunk.sha256,
                chunk.offset,
            ) != (source.target.binding_revision, capture_id, receipt_id, source.manifest.sha256, offset):
                raise unconfirmed()
            try:
                data = base64.b64decode(chunk.body_base64, validate=True)
            except (ValueError, binascii.Error):
                raise unconfirmed() from None
            if len(data) != length:
                raise unconfirmed()
            payload.extend(data)
        content = bytes(payload)
        decode(content, source.request(child_id))
        if self.source(session, capture_id, expected_revision) != (child_id, source):
            raise unconfirmed()
        return content, source.manifest
