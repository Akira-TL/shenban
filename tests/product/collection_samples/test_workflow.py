import hashlib
import io
import os
import struct
import wave
from datetime import timedelta
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch
from uuid import UUID, uuid4

from httpx import Response

from shenban.asr.config import load_model_config
from shenban.product.access import ProductAccess
from shenban.product.adaptation.policy import AdaptationPolicy, PolicyFile
from shenban.product.collections.models import CollectionView
from shenban.product.collections.plans.models import CollectionPlanManifest
from shenban.product.collections.sample_quality.models import (
    QualityPolicy,
    QualityPolicyApproval,
    QualityPolicyWithdrawal,
    QualityReport,
)
from shenban.product.collections.sample_quality.policy import QualityPolicyStore
from shenban.product.collections.sample_quality.signal import assess_recording
from shenban.product.collections.samples.models import CaptureContext, Confirmation, QualityJob, SampleAccepted
from shenban.product.deletion_requests import worker as deletion_worker
from shenban.product.recording_uploads.models import JobAccepted, RecordingJob, ReserveUpload, UploadReservation
from shenban.product.recording_uploads.policy import approve_test_capture
from shenban.product.responses import ApiReply
from tests.product.collection_sample_quality.support import sample_policy
from tests.product.deletion_requests.support import submit_recordings, wait_for_deletion
from tests.product.recording_uploads.support import ScannerPeer
from tests.product.support import ChildFixture

from .test_capture import CaptureCase


def pcm(quiet: int, strong: int = 8192, duration: int = 1000) -> bytes:
    out = io.BytesIO()
    lead = duration // 4
    quiet_pair = struct.pack("<hh", quiet, -quiet)
    strong_pair = struct.pack("<hh", strong, -strong)
    with wave.open(out, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        stream.writeframes(quiet_pair * (8 * lead) + strong_pair * (8 * (duration - lead)))
    return out.getvalue()


class SampleWorkflowTests(CaptureCase):
    def setUp(self) -> None:
        super().setUp()
        self.scanner = ScannerPeer()
        self.enterContext(patch.dict(os.environ, {"SHENBAN_RECORDING_CLAMD_SOCKET": "/controlled/scan.sock"}))
        self.enterContext(patch("shenban.product.recording_uploads.scanner.connect_scanner", self.scanner.connect))
        self.addCleanup(self.scanner.join)

    def publish_rules(self, manifest: CollectionPlanManifest, *, max_duration_ms: int = 1500) -> QualityPolicy:
        policy = sample_policy().model_copy(
            update={
                "policy_ref": manifest.quality_policy_ref,
                "version": manifest.quality_policy_version,
                "max_duration_ms": max_duration_ms,
            }
        )
        approval = QualityPolicyApproval(
            policy=policy,
            source_ref="仅供采集联动的合成质量审核",
            review_ref=uuid4(),
            review_version="synthetic-review-1",
            reviewed_by=uuid4(),
            review_status="approved",
            reviewed_at=self.now - timedelta(minutes=1),
            expires_at=self.now + timedelta(hours=1),
        )
        policy_path, approval_path = self.root / "quality.json", self.root / "quality-approval.json"
        policy_path.write_text(policy.model_dump_json(by_alias=True), encoding="utf-8")
        approval_path.write_text(approval.model_dump_json(by_alias=True), encoding="utf-8")
        return QualityPolicyStore(self.settings, self.clock).publish(policy_path, approval_path)

    def permit(self, child: ChildFixture) -> None:
        approve_test_capture(
            self.settings,
            UUID(child.actor_id),
            UUID(child.child.child_id),
            "recognition_adaptation",
            "仅供隔离联动的合成录音许可",
            self.now + timedelta(minutes=4),
            self.now + timedelta(minutes=6),
            clock=self.clock,
        )

    def upload(self, child: ChildFixture, collection: CollectionView, payload: bytes) -> UUID:
        body = ReserveUpload(
            child_id=collection.child_id,
            purpose="recognition_adaptation",
            consent_id=collection.consent_id,
            mime="audio/wav",
            byte_size=len(payload),
            expected_duration_ms=(len(payload) - 44) // 32,
            sha256=hashlib.sha256(payload).hexdigest(),
        )
        started = child.client.post(
            "/api/v1/recordings/uploads",
            json=body.model_dump(mode="json", by_alias=True),
            headers=child.headers(),
        )
        self.assertEqual(started.status_code, 201, started.text)
        upload = ApiReply[UploadReservation].model_validate_json(started.content).data
        put = child.client.put(
            upload.upload_url, content=payload, headers={"X-CSRF-Token": child.csrf, "Content-Type": "audio/wav"}
        )
        self.assertEqual(put.status_code, 204, put.text)
        closed = child.client.post(
            f"/api/v1/recordings/uploads/{upload.upload_id}/complete",
            json={"sha256": body.sha256},
            headers=child.headers(),
        )
        self.assertEqual(closed.status_code, 202, closed.text)
        job_id = ApiReply[JobAccepted].model_validate_json(closed.content).data.job_id
        processed = ApiReply[RecordingJob].model_validate_json(self.await_job(child, job_id).content).data
        self.assertEqual(processed.status, "succeeded", processed.error_code)
        assert processed.result_ref is not None
        return UUID(processed.result_ref)

    def await_job(self, child: ChildFixture, identifier: str | UUID) -> Response:
        stop = monotonic() + 7
        while monotonic() < stop:
            response: Response = child.client.get(f"/api/v1/jobs/{identifier}")
            self.assertEqual(response.status_code, 200, response.text)
            if response.json()["data"]["status"] not in ("queued", "running"):
                return response
            sleep(0.025)
        self.fail("未在等待窗口内取得实际终态")

    def submit(
        self,
        child: ChildFixture,
        collection: CollectionView,
        item: UUID,
        recording: UUID,
        attempt: UUID,
        key: str | None = None,
    ) -> SampleAccepted:
        response = child.client.post(
            f"/api/v1/collections/{collection.collection_id}/samples",
            json={"itemId": str(item), "attemptId": str(attempt), "recordingId": str(recording)},
            headers=child.headers(key),
        )
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(set(response.json()["data"]), {"sampleId", "qualityJobId"})
        return ApiReply[SampleAccepted].model_validate_json(response.content).data

    def capture(self, child: ChildFixture, collection: CollectionView) -> CaptureContext:
        response = child.client.get(f"/api/v1/collections/{collection.collection_id}/capture")
        self.assertEqual(response.status_code, 200, response.text)
        return ApiReply[CaptureContext].model_validate_json(response.content).data

    def quality(self, child: ChildFixture, identifier: UUID) -> QualityJob:
        return ApiReply[QualityJob].model_validate_json(self.await_job(child, identifier).content).data

    def test_audio_deletion_blocks_a_confirmed_sample_and_its_old_quality_job_before_cleanup(self) -> None:
        child, manifest, collection = self.approved_collection()
        self.publish_rules(manifest)
        self.permit(child)
        source = self.upload(child, collection, pcm(50))
        item, attempt, key = manifest.items[0].item_id, uuid4(), str(uuid4())
        sample = self.submit(child, collection, item, source, attempt, key)
        quality = self.quality(child, sample.quality_job_id).sample
        confirmation = child.client.post(
            f"/api/v1/samples/{sample.sample_id}/confirm",
            json={"expectedRevision": quality.revision},
            headers=child.headers(),
        )
        self.assertEqual(confirmation.status_code, 200, confirmation.text)
        self.assertTrue(self.capture(child, collection).samples[0].confirmed)

        waiting, release = Event(), Event()
        actual = deletion_worker.process

        def hold(access: ProductAccess, identifier: str) -> None:
            waiting.set()
            if release.wait(8):
                actual(access, identifier)

        with patch.object(deletion_worker, "process", side_effect=hold):
            try:
                receipt = submit_recordings(self, child, self.settings, self.now)
                self.assertTrue(waiting.wait(5))
                self.assertEqual(child.client.get(f"/api/v1/jobs/{sample.quality_job_id}").status_code, 404)
                self.assertEqual(self.capture(child, collection).samples, ())
                for retry_key in (key, str(uuid4())):
                    replay = child.client.post(
                        f"/api/v1/collections/{collection.collection_id}/samples",
                        json={"itemId": str(item), "attemptId": str(attempt), "recordingId": str(source)},
                        headers=child.headers(retry_key),
                    )
                    self.assertIn(replay.status_code, (403, 404, 410), replay.text)
            finally:
                release.set()
            finished = wait_for_deletion(self, child, receipt.job_id)
        self.assertEqual(finished.status, "succeeded", finished.error_code)
        assert finished.result is not None
        self.assertEqual(finished.result.collection_samples, 1)
        self.assertEqual(self.capture(child, collection).samples, ())

    def test_long_retake_reports_actual_duration_and_keeps_the_confirmed_sample(self) -> None:
        child, manifest, collection = self.approved_collection()
        self.publish_rules(manifest)
        self.permit(child)
        item = manifest.items[0].item_id
        previous = self.submit(child, collection, item, self.upload(child, collection, pcm(50)), uuid4())
        earlier = self.quality(child, previous.quality_job_id).sample
        self.assertEqual(earlier.status, "accepted")
        confirmed = child.client.post(
            f"/api/v1/samples/{previous.sample_id}/confirm",
            json={"expectedRevision": earlier.revision},
            headers=child.headers(),
        )
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        source = self.upload(child, collection, pcm(50, duration=60000))
        attempt = self.submit(child, collection, item, source, uuid4())
        sample = self.quality(child, attempt.quality_job_id).sample
        self.assertEqual(sample.status, "rejected")
        assert sample.quality is not None
        self.assertEqual(sample.quality.reasons, ("DURATION_TOO_LONG",))
        self.assertEqual(sample.quality.metrics.duration_ms, 60000)
        review = self.capture(child, collection)
        self.assertEqual(review.collection.confirmed_item_ids, (item,))
        self.assertEqual([value.sample_id for value in review.samples if value.confirmed], [previous.sample_id])

    def test_long_sample_that_passes_quality_is_not_given_to_a_short_model_window(self) -> None:
        child, manifest, collection = self.approved_collection(item_count=3)
        self.publish_rules(manifest, max_duration_ms=60000)
        self.permit(child)
        train, validation, test = (item.item_id for item in manifest.items)
        policy = AdaptationPolicy(
            policy_ref=uuid4(),
            plan_version_id=manifest.collection_plan_version_id,
            kind="recognition_adaptation",
            data_origin="synthetic",
            locale=manifest.locale,
            quality_policy_ref=manifest.quality_policy_ref,
            quality_policy_version=manifest.quality_policy_version,
            created_by=uuid4(),
            reviewed_by=uuid4(),
            review_ref=uuid4(),
            review_status="approved",
            source_ref="隔离长录音适配入口核对",
            reviewed_at=self.now - timedelta(minutes=1),
            expires_at=self.now + timedelta(hours=1),
            model=load_model_config(),
            device="cpu",
            steps=2,
            rank=1,
            learning_rate=0.0001,
            seed=7,
            thread_count=2,
            minimum_training_samples=1,
            validation_item_ids=(validation,),
            test_item_ids=(test,),
            max_validation_cer_delta=1,
            max_test_cer_delta=1,
            maximum_runtime_seconds=180,
        )
        for item, payload in ((train, pcm(50, duration=60000)), (validation, pcm(45)), (test, pcm(53))):
            record = self.upload(child, collection, payload)
            receipt = self.submit(child, collection, item, record, uuid4())
            scored = self.quality(child, receipt.quality_job_id).sample
            self.assertEqual(scored.status, "accepted")
            confirmed = child.client.post(
                f"/api/v1/samples/{scored.sample_id}/confirm",
                json={"expectedRevision": scored.revision},
                headers=child.headers(),
            )
            self.assertEqual(confirmed.status_code, 200, confirmed.text)
        policy_path = self.root / "adaptation.json"
        policy_path.write_text(PolicyFile(policies=(policy,)).model_dump_json(by_alias=True), encoding="utf-8")
        self.enterContext(patch.dict(os.environ, {"SHENBAN_PERSONAL_ADAPTATION_POLICIES": str(policy_path)}))
        endpoint = f"/api/v1/collections/{collection.collection_id}/build"
        preview = child.client.get(endpoint)
        self.assertEqual(preview.status_code, 200, preview.text)
        data = preview.json()["data"]
        self.assertEqual((data["available"], data["errorCode"]), (False, "ADAPTATION_SAMPLE_TOO_LONG"))
        self.assertEqual((data["trainingSamples"], data["validationSamples"], data["testSamples"]), (0, 1, 1))
        response = child.client.post(
            endpoint,
            json={
                "purpose": "recognition_adaptation",
                "consentId": str(collection.consent_id),
                "expectedRevision": data["collectionRevision"],
            },
            headers=child.headers(),
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["error"]["code"], "ADAPTATION_SAMPLE_TOO_LONG")
        self.assertIsNone(child.client.get(endpoint).json()["data"]["latestJob"])
        self.assertCountEqual(self.capture(child, collection).collection.confirmed_item_ids, (train, validation, test))

    def test_review_keeps_an_earlier_qualified_recording_when_the_latest_attempt_failed(self) -> None:
        child, manifest, collection = self.approved_collection()
        self.publish_rules(manifest)
        self.permit(child)
        item = manifest.items[0].item_id
        earlier = self.submit(child, collection, item, self.upload(child, collection, pcm(50)), uuid4())
        self.assertEqual(self.quality(child, earlier.quality_job_id).sample.status, "accepted")
        latest = self.submit(child, collection, item, self.upload(child, collection, pcm(2300)), uuid4())
        self.assertEqual(self.quality(child, latest.quality_job_id).sample.status, "rejected")
        review = self.capture(child, collection)
        self.assertEqual([sample.sample_id for sample in review.samples], [latest.sample_id, earlier.sample_id])
        self.assertEqual(review.collection.confirmed_item_ids, ())
        self.now += timedelta(minutes=7)
        self.assertEqual(self.capture(child, collection).samples, ())

    def test_removing_a_sample_decreases_the_count_without_deleting_the_uploaded_audio(self) -> None:
        child, manifest, collection = self.approved_collection()
        self.publish_rules(manifest)
        self.permit(child)
        waveform = pcm(50)
        audio = self.upload(child, collection, waveform)
        submitted = self.submit(child, collection, manifest.items[0].item_id, audio, uuid4())
        sample = self.quality(child, submitted.quality_job_id).sample
        path = f"/api/v1/samples/{sample.sample_id}"
        entered = child.client.post(
            path + "/confirm", json={"expectedRevision": sample.revision}, headers=child.headers()
        )
        self.assertEqual(entered.status_code, 200, entered.text)
        current = ApiReply[Confirmation].model_validate_json(entered.content).data
        self.assertEqual(current.confirmed_count, 1)
        body = {"expectedRevision": current.sample.revision, "reason": "核对后移除这条采集样本"}

        outsider = self.registered_child()
        prohibited = outsider.client.request("DELETE", path, json=body, headers=outsider.headers())
        self.assertEqual(prohibited.status_code, 404, prohibited.text)
        outdated = child.client.request(
            "DELETE", path, json={**body, "expectedRevision": sample.revision}, headers=child.headers()
        )
        self.assertEqual(outdated.status_code, 409, outdated.text)
        self.assertEqual(self.capture(child, collection).collection.confirmed_item_ids, (sample.item_id,))
        key = str(uuid4())
        for _ in range(2):
            removed = child.client.request("DELETE", path, json=body, headers=child.headers(key))
            self.assertEqual(removed.status_code, 204, removed.text)
            self.assertEqual(removed.content, b"")
        after = self.capture(child, collection)
        self.assertEqual(after.collection.confirmed_item_ids, ())
        self.assertEqual(after.collection.revision, current.collection_revision + 1)
        self.assertEqual(after.samples, ())
        self.assertEqual(child.client.get(f"/api/v1/jobs/{submitted.quality_job_id}").status_code, 404)
        restored = child.client.post(
            path + "/confirm",
            json={"expectedRevision": current.sample.revision},
            headers=child.headers(),
        )
        self.assertEqual(restored.status_code, 404, restored.text)
        media = child.client.get(f"/api/v1/recordings/{audio}/media?purpose=recognition_adaptation")
        self.assertEqual(media.status_code, 200, media.text)
        self.assertEqual(media.content, waveform)

    def test_passed_check_requires_explicit_confirmation_and_failed_retake_preserves_prior_sample(self) -> None:
        child, manifest, collection = self.approved_collection()
        self.publish_rules(manifest)
        self.assertFalse(self.capture(child, collection).recording_available)
        self.permit(child)
        self.assertTrue(self.capture(child, collection).recording_available)
        item = manifest.items[0].item_id
        good = pcm(50)
        trusted = self.upload(child, collection, good)
        attempt, key = uuid4(), str(uuid4())
        initial = self.submit(child, collection, item, trusted, attempt, key)
        self.assertEqual(self.submit(child, collection, item, trusted, attempt, key), initial)
        self.assertEqual(self.submit(child, collection, item, trusted, attempt), initial)
        job = self.quality(child, initial.quality_job_id)
        self.assertEqual((job.status, job.sample.status, job.sample.confirmed), ("succeeded", "accepted", False))
        report = job.sample.quality
        assert report is not None
        self.assertEqual(report.metrics.duration_ms, 1000)
        self.assertEqual((report.checks.volume, report.checks.noise, report.checks.duration), ("pass", "pass", "pass"))
        self.assertEqual(self.capture(child, collection).collection.confirmed_item_ids, ())
        self.assertEqual(
            child.client.get(f"/api/v1/recordings/{trusted}/media?purpose=recognition_adaptation").content,
            good,
        )

        confirmation_url = f"/api/v1/samples/{initial.sample_id}/confirm"
        confirm_key = str(uuid4())
        body = {"expectedRevision": job.sample.revision}
        response = child.client.post(confirmation_url, json=body, headers=child.headers(confirm_key))
        self.assertEqual(response.status_code, 200, response.text)
        original = ApiReply[Confirmation].model_validate_json(response.content).data
        self.assertTrue(original.sample.confirmed)
        self.assertEqual((original.confirmed_count, original.collection_revision), (1, 2))
        replay = child.client.post(confirmation_url, json=body, headers=child.headers(confirm_key))
        self.assertEqual(replay.json()["data"], response.json()["data"])

        noisy = self.upload(child, collection, pcm(2300))
        retry = self.submit(child, collection, item, noisy, uuid4())
        quality = self.quality(child, retry.quality_job_id)
        self.assertEqual((quality.status, quality.sample.status), ("succeeded", "rejected"))
        report = quality.sample.quality
        assert report is not None
        self.assertEqual(report.checks.noise, "fail")
        self.assertIn("BACKGROUND_NOISE_HIGH", report.reasons)
        blocked = child.client.post(
            f"/api/v1/samples/{retry.sample_id}/confirm",
            json={"expectedRevision": quality.sample.revision, "replacesSampleId": str(initial.sample_id)},
            headers=child.headers(),
        )
        self.assertEqual(blocked.status_code, 409, blocked.text)
        scope = self.capture(child, collection)
        self.assertEqual(scope.collection.confirmed_item_ids, (item,))
        self.assertEqual({value.sample_id for value in scope.samples if value.confirmed}, {initial.sample_id})
        self.assertEqual({value.sample_id for value in scope.samples}, {initial.sample_id, retry.sample_id})

        short = self.upload(child, collection, pcm(50, duration=120))
        short_attempt = self.submit(child, collection, item, short, uuid4())
        checked = self.quality(child, short_attempt.quality_job_id).sample.quality
        assert checked is not None
        self.assertEqual((checked.metrics.duration_ms, checked.checks.duration), (120, "fail"))
        self.assertEqual(self.capture(child, collection).collection.confirmed_item_ids, (item,))

        replacement_audio = self.upload(child, collection, pcm(60, strong=7000))
        replacement = self.submit(child, collection, item, replacement_audio, uuid4())
        current = self.quality(child, replacement.quality_job_id).sample
        self.assertFalse(current.confirmed)
        self.assertEqual(current.status, "accepted")
        endpoint = f"/api/v1/samples/{replacement.sample_id}/confirm"
        stale = child.client.post(endpoint, json={"expectedRevision": current.revision}, headers=child.headers())
        self.assertEqual(stale.status_code, 409, stale.text)
        replaced = child.client.post(
            endpoint,
            json={"expectedRevision": current.revision, "replacesSampleId": str(initial.sample_id)},
            headers=child.headers(),
        )
        self.assertEqual(replaced.status_code, 200, replaced.text)
        evidence = ApiReply[Confirmation].model_validate_json(replaced.content).data
        self.assertEqual((evidence.confirmed_count, evidence.collection_revision), (1, 3))
        self.assertEqual(
            {value.sample_id for value in self.capture(child, collection).samples if value.confirmed},
            {replacement.sample_id},
        )
        self.assertFalse(self.quality(child, initial.quality_job_id).sample.confirmed)
        self.now += timedelta(minutes=7)
        self.assertEqual(self.capture(child, collection).collection.confirmed_item_ids, ())

    def test_quality_policy_withdrawn_during_measurement_prevents_the_result_from_being_published(self) -> None:
        child, manifest, collection = self.approved_collection()
        policy = self.publish_rules(manifest)
        self.permit(child)
        audio = self.upload(child, collection, pcm(50))
        measuring, release = Event(), Event()

        def wait_after_measuring(payload: bytes, rules: QualityPolicy) -> QualityReport:
            result = assess_recording(payload, rules)
            measuring.set()
            if not release.wait(6):
                raise OSError("未能完成并发撤回用例")
            return result

        with patch("shenban.product.collections.samples.worker.assess_recording", side_effect=wait_after_measuring):
            accepted = self.submit(child, collection, manifest.items[0].item_id, audio, uuid4())
            try:
                self.assertTrue(measuring.wait(5))
                QualityPolicyStore(self.settings, self.clock).withdraw(
                    QualityPolicyWithdrawal(
                        policy_ref=policy.policy_ref,
                        version=policy.version,
                        withdrawn_by=uuid4(),
                        reason="验证审批撤回",
                    )
                )
            finally:
                release.set()
            job = self.quality(child, accepted.quality_job_id)
        self.assertEqual((job.status, job.error_code), ("failed", "QUALITY_POLICY_WITHDRAWN"))
        self.assertEqual(job.sample.status, "quality_failed")
        self.assertIsNone(job.sample.quality)
        self.assertFalse(self.capture(child, collection).recording_available)
