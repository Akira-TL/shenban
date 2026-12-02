from shenban.product.recordings.models import RecordingView
from shenban.product.responses import ApiReply
from tests.product.collections.test_access import CollectionCase

from .support import UploadCase
from .test_upload import waveform


class SupplementTests(UploadCase, CollectionCase):
    def test_guardian_can_process_and_replay_the_whole_sixty_second_recording(self) -> None:
        consent = self.grant(self.guardian, "recognition_adaptation")
        self.approve("recognition_adaptation")
        context = self.context_for("recognition_adaptation")
        self.assertEqual((context.max_duration_ms, context.max_bytes), (60000, 1920044))
        self.assertEqual(context.consent_id, consent.consent_id)
        original = waveform(60000)
        tail = b"\x00\x04" * 320
        payload = original[: -len(tail)] + tail
        body = self.request(payload, "recognition_adaptation")
        upload = self.reserve(body)
        self.assertEqual(self.put(upload, payload).status_code, 204)
        job = self.job(self.complete(upload, body))
        self.assertEqual(job.status, "succeeded", job.error_code)
        self.assertEqual(self.peer.seen, [payload])
        media = self.device.get(f"/api/v1/recordings/{job.result_ref}")
        self.assertEqual(media.status_code, 200, media.text)
        result = ApiReply[RecordingView].model_validate_json(media.content).data
        self.assertEqual((result.duration_ms, result.byte_size), (60000, 1920044))
        replay = self.device.get(result.media_path, headers={"Range": "bytes=-640"})
        self.assertEqual(replay.status_code, 206)
        self.assertEqual(replay.content, tail)

    def test_long_recordings_require_the_recognition_purpose_and_current_capture_permit(self) -> None:
        self.grant(self.guardian, "recognition_adaptation")
        ordinary = self.context_for("service")
        self.assertEqual((ordinary.max_duration_ms, ordinary.max_bytes), (30000, 960044))
        payload = waveform(60000)
        service = self.request(payload)
        supplement = self.request(payload, "recognition_adaptation")
        fixture = self.context_for("recognition_adaptation")
        self.assertTrue(fixture.fixture_only)
        self.assertEqual((fixture.max_duration_ms, fixture.max_bytes), (30000, 960044))
        for body, status in ((service, 413), (supplement, 503)):
            reply = self.device.post(
                "/api/v1/recordings/uploads", json=body.model_dump(mode="json", by_alias=True), headers=self.headers()
            )
            self.assertEqual(reply.status_code, status, reply.text)
        self.approve("recognition_adaptation")
        beyond = supplement.model_copy(update={"byte_size": len(payload) + 2})
        reply = self.device.post(
            "/api/v1/recordings/uploads", json=beyond.model_dump(mode="json", by_alias=True), headers=self.headers()
        )
        self.assertEqual(reply.status_code, 413, reply.text)
        self.assertEqual(self.peer.seen, [])
