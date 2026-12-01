import hashlib
import io
import wave
from dataclasses import replace
from datetime import timedelta
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict

from shenban.product.identity import provision_identity
from shenban.product.identity.models import LoginRequest, Role
from shenban.product.recordings.models import RecordingView
from shenban.product.responses import ApiReply

from .support import RecordingCase


class RecordingFacts(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)
    createdAt: AwareDatetime
    updatedAt: AwareDatetime
    createdBy: UUID


class RecordingReadTests(RecordingCase):
    def test_real_fixture_metadata_and_stream_use_the_actual_wave_without_exposing_storage(self) -> None:
        recording = self.stage()
        metadata = self.owner.client.get(f"/api/v1/recordings/{recording.recording_id}")
        self.assertEqual(metadata.status_code, 200)
        reply = ApiReply[RecordingView].model_validate_json(metadata.content)
        self.assertEqual(reply.data, recording)
        facts = ApiReply[RecordingFacts].model_validate_json(metadata.content).data
        self.assertEqual(facts.createdAt, self.now)
        self.assertEqual(facts.updatedAt, facts.createdAt)
        self.assertEqual(str(facts.createdBy), self.owner.actor_id)
        self.assertEqual(metadata.headers.get("cache-control"), "no-store")
        media = self.owner.client.get(recording.media_path)
        self.assertEqual(media.status_code, 200)
        self.assertEqual(media.headers.get("content-type"), "audio/wav")
        self.assertEqual(media.headers.get("cache-control"), "no-store")
        self.assertEqual(len(media.content), recording.byte_size)
        self.assertEqual(hashlib.sha256(media.content).hexdigest(), recording.sha256)
        with wave.open(io.BytesIO(media.content), "rb") as decoded:
            self.assertEqual((decoded.getnchannels(), decoded.getsampwidth(), decoded.getframerate()), (1, 2, 16000))
            self.assertEqual(decoded.getnframes(), 16000)
        for private in ("storageKey", str(self.input_path), str(self.root), "signedUrl"):
            self.assertTrue(private not in metadata.text)

    def test_single_range_suffix_open_end_and_invalid_ranges_are_authorized(self) -> None:
        recording = self.stage()
        for value, length, content_range in (
            ("bytes=0-43", 44, f"bytes 0-43/{recording.byte_size}"),
            ("bytes=-16", 16, f"bytes {recording.byte_size - 16}-{recording.byte_size - 1}/{recording.byte_size}"),
            (
                f"bytes={recording.byte_size - 16}-",
                16,
                f"bytes {recording.byte_size - 16}-{recording.byte_size - 1}/{recording.byte_size}",
            ),
        ):
            response = self.owner.client.get(recording.media_path, headers={"Range": value})
            self.assertEqual(response.status_code, 206)
            self.assertEqual((len(response.content), response.headers["content-range"]), (length, content_range))
            self.assertEqual(response.headers["cache-control"], "no-store")
        for value in ("bytes=0-1,4-6", "bytes=-0", "bytes=4-1", "items=0-1", "bytes=999999-", "bytes=-"):
            response = self.owner.client.get(recording.media_path, headers={"Range": value})
            self.assertEqual(response.status_code, 416)
            self.assertEqual(response.headers["content-range"], f"bytes */{recording.byte_size}")

    def test_sessions_purpose_source_and_child_boundaries_reject(self) -> None:
        recording = self.stage()
        path = f"/api/v1/recordings/{recording.recording_id}"
        with self.client() as unauthenticated:
            self.assertEqual(unauthenticated.get(recording.media_path).status_code, 401)
        issued = provision_identity(self.settings, "其他家庭", (Role.GUARDIAN,), clock=lambda: self.now)
        with self.client() as other:
            other.post(
                "/api/v1/session/login", json=LoginRequest(credential=issued.credential).model_dump(by_alias=True)
            )
            self.assertIn(other.get(path).status_code, (403, 404))
            self.assertIn(other.get(recording.media_path).status_code, (403, 404))
        self.assertEqual(self.owner.client.get(path + "/media").status_code, 422)
        wrong = self.owner.client.get(path + "/media?purpose=model_improvement")
        self.assertIn(wrong.status_code, (403, 404))
        duplicate = self.owner.client.get(path + "/media?purpose=service&purpose=service")
        self.assertEqual(duplicate.status_code, 422)
        self.assertEqual(self.owner.client.get(f"/api/v1/recordings/{uuid4()}").status_code, 404)
        self.settings = replace(self.settings, allow_synthetic_data=False)
        with self.client() as closed:
            closed.cookies.update(self.owner.client.cookies)
            self.assertEqual(closed.get(path).status_code, 404)

    def test_retention_and_missing_files_do_not_return_success(self) -> None:
        recording = self.stage()
        self.now = recording.retention_until
        self.assertIn(self.owner.client.get(recording.media_path).status_code, (404, 410))
        self.now -= timedelta(seconds=1)
        stored = self.settings.database_path.parent / "recording-media" / f"{recording.recording_id}.wav"
        stored.unlink()
        self.assertEqual(self.owner.client.get(recording.media_path).status_code, 404)
