import hashlib
import os
import socket
import struct
from collections.abc import Callable
from datetime import timedelta
from threading import Thread
from unittest.mock import patch
from uuid import UUID, uuid4

from httpx import Response

from shenban.product.children.models import ConsentPurpose
from shenban.product.database import connect
from shenban.product.recording_uploads.models import (
    CompleteUpload,
    JobAccepted,
    RecordingJob,
    ReserveUpload,
    UploadContext,
    UploadReservation,
)
from shenban.product.recording_uploads.policy import approve_test_capture
from shenban.product.responses import ApiReply
from tests.product.child_workspace.support import WorkspaceCase

from .test_upload import waveform


class ScannerPeer:
    def __init__(self) -> None:
        self.reply = b"stream: OK\0"
        self.seen: list[bytes] = []
        self.threads: list[Thread] = []
        self.after_receive: Callable[[], None] | None = None

    def connect(self, path: str) -> socket.socket:
        local, peer = socket.socketpair()
        assert path == "/controlled/scan.sock"
        thread = Thread(target=self.respond, args=(peer,))
        self.threads.append(thread)
        thread.start()
        return local

    def respond(self, channel: socket.socket) -> None:
        with channel, channel.makefile("rb") as stream:
            channel.settimeout(5)
            assert stream.read(10) == b"zINSTREAM\0"
            received = bytearray()
            while size := struct.unpack("!I", stream.read(4))[0]:
                received.extend(stream.read(size))
            self.seen.append(bytes(received))
            if self.after_receive:
                self.after_receive()
            channel.sendall(self.reply)

    def join(self) -> None:
        for thread in self.threads:
            thread.join(10)
            assert not thread.is_alive()


class UploadCase(WorkspaceCase):
    def setUp(self) -> None:
        super().setUp()
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "SHENBAN_RECORDING_TEST_RETENTION_SECONDS": "600",
                    "SHENBAN_RECORDING_CLAMD_SOCKET": "/controlled/scan.sock",
                },
            )
        )
        self.peer = ScannerPeer()
        self.enterContext(patch("shenban.product.recording_uploads.scanner.connect_scanner", self.peer.connect))
        self.addCleanup(self.peer.join)
        self.guardian = self.registered_child(model_improvement=True)
        self.device = self.guardian.client
        self.csrf = self.guardian.csrf
        self.child = self.guardian.child.child_id
        self.actor = self.guardian.actor_id
        self.payload = waveform()

    def headers(self, key: str | None = None) -> dict[str, str]:
        return {"X-CSRF-Token": self.csrf, "Idempotency-Key": key or str(uuid4())}

    def enter_child(self) -> None:
        session = self.child_mode(self.guardian)
        self.csrf = session.meta.csrf_token
        self.actor = str(self.device.get("/api/v1/me").json()["data"]["userId"])

    def context_for(self, purpose: ConsentPurpose) -> UploadContext:
        response = self.device.get(
            f"/api/v1/children/{self.child}/recording-upload-context", params={"purpose": purpose}
        )
        self.assertEqual(response.status_code, 200, response.text)
        return ApiReply[UploadContext].model_validate_json(response.content).data

    def request(self, payload: bytes, purpose: ConsentPurpose = "service") -> ReserveUpload:
        context = self.context_for(purpose)
        return ReserveUpload(
            child_id=UUID(self.child),
            purpose=purpose,
            consent_id=UUID(context.consent_id),
            mime="audio/wav",
            byte_size=len(payload),
            expected_duration_ms=(len(payload) - 44 + 16) // 32,
            sha256=hashlib.sha256(payload).hexdigest(),
        )

    def reserve(self, body: ReserveUpload, key: str | None = None) -> UploadReservation:
        response = self.device.post(
            "/api/v1/recordings/uploads", json=body.model_dump(mode="json", by_alias=True), headers=self.headers(key)
        )
        self.assertEqual(response.status_code, 201, response.text)
        return ApiReply[UploadReservation].model_validate_json(response.content).data

    def put(self, upload: UploadReservation, payload: bytes) -> Response:
        value: Response = self.device.put(
            upload.upload_url, content=payload, headers={"X-CSRF-Token": self.csrf, "Content-Type": "audio/wav"}
        )
        return value

    def complete(self, upload: UploadReservation, body: ReserveUpload, key: str | None = None) -> str:
        response = self.device.post(
            f"/api/v1/recordings/uploads/{upload.upload_id}/complete",
            json=CompleteUpload(sha256=body.sha256).model_dump(by_alias=True),
            headers=self.headers(key),
        )
        self.assertEqual(response.status_code, 202, response.text)
        return ApiReply[JobAccepted].model_validate_json(response.content).data.job_id

    def job(self, job_id: str) -> RecordingJob:
        response = self.device.get(f"/api/v1/jobs/{job_id}")
        self.assertEqual(response.status_code, 200, response.text)
        return ApiReply[RecordingJob].model_validate_json(response.content).data

    def approve(self, purpose: ConsentPurpose = "service") -> str:
        return approve_test_capture(
            self.settings,
            UUID(self.actor),
            UUID(self.child),
            purpose,
            "controlled-test-authorization",
            self.now + timedelta(minutes=3),
            self.now + timedelta(minutes=7),
            clock=lambda: self.now,
        )

    def count(self, table: str) -> int:
        with connect(self.settings) as connection:
            return int(connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0])
