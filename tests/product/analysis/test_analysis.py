from datetime import UTC, datetime, timedelta
from uuid import uuid4

from shenban.product.contents.models import AgeRange, CompletionPolicy, PracticeItem
from shenban.product.contents.package import Withdrawal
from shenban.product.database import connect
from shenban.product.recording_uploads.models import PracticeRecordingRef
from shenban.product.recordings.files import storage_root
from shenban.product.training_practice.models import TrainingSession
from tests.product.recording_uploads.test_upload import waveform
from tests.product.support import ChildFixture
from tests.product.training_practice.test_completion_recording import RecordedCompletionCase


class AnalysisTests(RecordedCompletionCase):
    @property
    def analysis_path(self) -> str:
        return f"/api/v1/children/{self.owner.child.child_id}/analysis"

    def test_empty_analysis_reports_missing_evidence_for_the_guardian(self) -> None:
        result = self.owner.client.get(self.analysis_path)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertEqual(result.headers["x-request-id"], result.json()["meta"]["requestId"])
        self.assertEqual(
            result.json()["data"],
            {
                "childId": self.owner.child.child_id,
                "today": "2026-12-01",
                "period": {"start": "2026-11-25", "end": "2026-12-01", "timezone": "Asia/Shanghai"},
                "updatedAt": "2026-12-01T08:00:00Z",
                "phonemes": [],
                "errors": [],
                "errorReason": "ERROR_TYPES_UNAVAILABLE",
                "sampleCount": 0,
                "confidence": None,
                "algorithmVersion": None,
                "analysisVersion": None,
                "versions": [],
                "score": None,
                "reason": "ASSESSMENT_UNAVAILABLE",
                "examples": [],
            },
        )

    def test_unknown_version_requires_the_current_guardian(self) -> None:
        params = {"analysisVersion": "unreleased-v1"}
        result = self.owner.client.get(self.analysis_path, params=params)
        self.assertEqual(result.status_code, 404, result.text)
        self.assertEqual(result.json()["error"]["code"], "ANALYSIS_VERSION_UNAVAILABLE")
        outsider = self.registered_child()
        ordinary = outsider.client.get(self.analysis_path)
        versioned = outsider.client.get(self.analysis_path, params=params)
        self.assertEqual((ordinary.status_code, versioned.status_code), (404, 404))
        self.assertEqual(ordinary.json()["error"]["message"], versioned.json()["error"]["message"])
        self.assertNotIn("data", versioned.json())
        child = self.child_actor(self.owner)
        self.assertEqual(child.client.get(self.analysis_path, params=params).status_code, 403)
        with self.client() as anonymous:
            self.assertEqual(anonymous.get(self.analysis_path, params=params).status_code, 401)

    def test_rejects_invalid_or_ambiguous_periods_and_versions(self) -> None:
        for params in (
            [("start", "2026-12-01")],
            [("start", "2026-12-2"), ("end", "2026-12-03")],
            [("start", "2026-12-02"), ("end", "2026-12-01")],
            [("start", "2026-12-01"), ("start", "2026-11-30"), ("end", "2026-12-01")],
            [("analysisVersion", "unreleased-v1"), ("analysisVersion", "unreleased-v2")],
        ):
            with self.subTest(params=params):
                result = self.owner.client.get(self.analysis_path, params=params)
                self.assertEqual(result.status_code, 422, result.text)

    def test_revoking_necessary_service_denies_analysis_and_version_lookup(self) -> None:
        before = self.owner.client.get(self.analysis_path)
        self.assertEqual(before.status_code, 200, before.text)
        with connect(self.settings) as conn:
            current = conn.execute(
                "SELECT consent_id,revision FROM product_consents WHERE child_id=? AND purpose='service'",
                (self.owner.child.child_id,),
            ).fetchone()
        assert current is not None
        revoked = self.owner.client.post(
            f"/api/v1/consents/{current[0]}/revoke",
            json={"reason": "撤回测试授权", "expectedRevision": current[1]},
            headers=self.owner.headers(),
        )
        self.assertEqual(revoked.status_code, 200, revoked.text)
        for params in ({}, {"analysisVersion": "unreleased-v1"}):
            result = self.owner.client.get(self.analysis_path, params=params)
            self.assertEqual(result.status_code, 403, result.text)
            self.assertNotIn("data", result.json())

    def submit_recorded(self, child: ChildFixture, training: TrainingSession, item: PracticeItem) -> tuple[str, str]:
        proof = PracticeRecordingRef(
            training_session_id=training.training_session_id, item_id=item.item_id, attempt_id=uuid4()
        )
        recorded = self.authorized_recording(child, proof, waveform())
        self.assertEqual(recorded.status, "succeeded")
        assert recorded.result_ref is not None
        attempt_id = str(proof.attempt_id)
        result = child.client.post(
            f"/api/v1/training-sessions/{training.training_session_id}/attempts",
            json={
                "attemptId": attempt_id,
                "itemId": str(item.item_id),
                "recordingId": recorded.result_ref,
                "activeIntervals": [],
            },
            headers=child.headers(attempt_id),
        )
        self.assertEqual(result.status_code, 202, result.text)
        self.assertEqual(result.json()["data"]["status"], "unscored")
        return attempt_id, recorded.result_ref

    def test_analysis_uses_submission_day_and_returns_playable_unscored_examples(self) -> None:
        self.now = datetime(2026, 12, 1, 15, 59, 59, tzinfo=UTC)
        self.owner = self.registered_child()
        course, (first, second) = self.course()
        child, training = self.begin(course)
        first_attempt, _ = self.submit_recorded(child, training, first)
        self.now += timedelta(seconds=1)
        second_attempt, second_recording = self.submit_recorded(child, training, second)

        yesterday = self.owner.client.get(self.analysis_path, params={"start": "2026-12-01", "end": "2026-12-01"})
        self.assertEqual(yesterday.status_code, 200, yesterday.text)
        self.assertEqual([entry["attemptId"] for entry in yesterday.json()["data"]["examples"]], [first_attempt])
        today = self.owner.client.get(self.analysis_path, params={"start": "2026-12-02", "end": "2026-12-02"})
        self.assertEqual(today.status_code, 200, today.text)
        data = today.json()["data"]
        self.assertEqual((data["today"], data["sampleCount"], data["confidence"]), ("2026-12-02", 0, None))
        original = f"/api/v1/recordings/{second_recording}/media?purpose=service"
        reference = f"/api/v1/contents/{course.version_id}/assets/{second.audio_asset_id}"
        self.assertEqual(
            data["examples"],
            [
                {
                    "attemptId": second_attempt,
                    "itemId": str(second.item_id),
                    "contentVersionId": str(course.version_id),
                    "itemLabel": "p",
                    "submittedAt": "2026-12-01T16:00:00Z",
                    "status": "unscored",
                    "originalAudioUrl": original,
                    "referenceAudioUrl": reference,
                },
            ],
        )
        summary = self.owner.client.get(self.analysis_path)
        self.assertEqual(summary.status_code, 200, summary.text)
        period = summary.json()["data"]["period"]
        self.assertEqual(period, {"start": "2026-11-26", "end": "2026-12-02", "timezone": "Asia/Shanghai"})
        self.assertEqual(
            [entry["attemptId"] for entry in summary.json()["data"]["examples"]], [second_attempt, first_attempt]
        )
        media = self.owner.client.get(original, headers={"Range": "bytes=0-43"})
        self.assertEqual((media.status_code, media.headers.get("content-type")), (206, "audio/wav"))
        demonstration = self.owner.client.get(reference)
        self.assertEqual((demonstration.status_code, demonstration.headers.get("content-type")), (200, "audio/wav"))

    def test_omits_a_mismatched_receipt_but_keeps_the_approved_audio_example_when_the_file_is_missing(self) -> None:
        course, (first, second) = self.course()
        child, training = self.begin(course)
        attempt, recording = self.submit_recorded(child, training, first)
        other_attempt, other_recording = self.submit_recorded(child, training, second)
        initial = self.owner.client.get(self.analysis_path)
        self.assertEqual(initial.status_code, 200, initial.text)
        self.assertEqual({entry["attemptId"] for entry in initial.json()["data"]["examples"]}, {attempt, other_attempt})

        with connect(self.settings) as conn:
            conn.execute(
                "UPDATE product_training_attempts SET item_id=? WHERE attempt_id=?", (str(second.item_id), attempt)
            )
        (storage_root(self.settings) / f"{other_recording}.wav").unlink()

        result = self.owner.client.get(self.analysis_path)
        self.assertEqual(result.status_code, 200, result.text)
        (remaining,) = result.json()["data"]["examples"]
        self.assertEqual(remaining["attemptId"], other_attempt)
        self.assertIsNone(remaining["originalAudioUrl"])
        self.assertNotIn("syntheticReferenceText", remaining)
        self.assertEqual(
            remaining["referenceAudioUrl"], f"/api/v1/contents/{course.version_id}/assets/{second.audio_asset_id}"
        )
        media = self.owner.client.get(
            f"/api/v1/recordings/{recording}/media?purpose=service", headers={"Range": "bytes=0-43"}
        )
        self.assertEqual(media.status_code, 206)

    def test_missing_word_audio_allows_synthesis_of_the_still_published_item_text(self) -> None:
        base = self.material("word", number=84)
        image, audio = self.media(85, "image"), self.media(85, "audio")
        item = PracticeItem(
            kind="word",
            item_id=uuid4(),
            text="喝水",
            pinyin="hē shuǐ",
            phonemes=("h", "sh"),
            mouth_hint="测试词卡提示",
            audio_asset_id=audio.asset_id,
            image_asset_id=image.asset_id,
        )
        course = base.model_copy(
            update={
                "age_range": AgeRange(min_years=5, max_years=12),
                "items": (item,),
                "files": (*base.files, image, audio),
                "completion_policy": CompletionPolicy(
                    completion_policy_id=uuid4(),
                    required_item_ids=(item.item_id,),
                    skippable_item_ids=(),
                    condition="完成测试词语练习",
                ),
            }
        )
        self.publish(course)
        child, training = self.begin(course)
        attempt, recording = self.submit_recorded(child, training, item)
        initial = self.owner.client.get(self.analysis_path)
        self.assertEqual(initial.status_code, 200, initial.text)
        (before,) = initial.json()["data"]["examples"]
        self.assertEqual(before["attemptId"], attempt)
        self.assertNotIn("syntheticReferenceText", before)

        (storage_root(self.settings) / f"{recording}.wav").unlink()
        confirmed = self.owner.client.get(self.analysis_path)
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertEqual(
            confirmed.json()["data"]["examples"],
            [{**before, "originalAudioUrl": None, "syntheticReferenceText": item.text}],
        )
        self.assertEqual(self.owner.client.get(before["originalAudioUrl"]).status_code, 404)
        self.importer.withdraw(Withdrawal(version_id=course.version_id, withdrawn_by=self.author, reason="测试下架"))
        revoked = self.owner.client.get(self.analysis_path)
        self.assertEqual(revoked.status_code, 200, revoked.text)
        self.assertEqual(revoked.json()["data"]["examples"], [])

    def test_withdrawn_reference_and_revoked_capture_do_not_expose_audio(self) -> None:
        course, (first, _) = self.course()
        child, training = self.begin(course)
        attempt, _ = self.submit_recorded(child, training, first)
        initial = self.owner.client.get(self.analysis_path)
        self.assertEqual(initial.status_code, 200, initial.text)
        example = initial.json()["data"]["examples"][0]
        old_reference = example["referenceAudioUrl"]
        old_original = example["originalAudioUrl"]

        self.importer.withdraw(Withdrawal(version_id=course.version_id, withdrawn_by=self.author, reason="测试下架"))
        result = self.owner.client.get(self.analysis_path)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(
            result.json()["data"]["examples"],
            [{**example, "attemptId": attempt, "referenceAudioUrl": None}],
        )
        self.assertEqual(self.owner.client.get(old_reference).status_code, 410)

        with connect(self.settings) as conn:
            conn.execute(
                "UPDATE recording_test_capture_permits SET revoked_at=? WHERE actor_id=?",
                (self.now.timestamp(), child.actor_id),
            )
        revoked = self.owner.client.get(self.analysis_path)
        self.assertEqual(revoked.status_code, 200, revoked.text)
        self.assertEqual(revoked.json()["data"]["examples"], [])
        self.assertEqual(self.owner.client.get(old_original).status_code, 403)
