from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from time import monotonic, sleep
from uuid import UUID, uuid4

from httpx import Response

from shenban.product.contents.package import ContentPackage
from shenban.product.database import connect
from shenban.product.identity import issue_credential
from shenban.product.recording_uploads.models import PracticeRecordingRef
from shenban.product.recording_uploads.policy import approve_test_capture
from shenban.product.responses import ApiReply
from shenban.product.training_practice.models import TrainingSession
from tests.product.deletion_requests.support import REQUESTS, wait_for_deletion
from tests.product.recording_uploads.test_upload import waveform
from tests.product.support import ChildFixture
from tests.product.training_practice.support import SESSIONS
from tests.product.training_practice.test_recordings import RecordedPracticeCase


class RecordedCompletionCase(RecordedPracticeCase):
    def begin(self, course: ContentPackage, task: str | None = None) -> tuple[ChildFixture, TrainingSession]:
        child = self.child_actor(self.owner)
        approve_test_capture(
            self.settings,
            UUID(child.actor_id),
            UUID(child.child.child_id),
            "service",
            "completion-audio-test-authority",
            self.now + timedelta(minutes=2),
            self.now + timedelta(minutes=7),
            clock=lambda: self.now,
        )
        opened = child.client.post(
            SESSIONS,
            json={
                "childId": child.child.child_id,
                "taskInstanceId": task,
                "contentVersionId": str(course.version_id),
            },
            headers=child.headers(),
        )
        self.assertEqual(opened.status_code, 201, opened.text)
        return child, ApiReply[TrainingSession].model_validate_json(opened.content).data

    def recorded_attempt(self, child: ChildFixture, training: TrainingSession, item_id: UUID) -> None:
        reference = PracticeRecordingRef(
            training_session_id=training.training_session_id, item_id=item_id, attempt_id=uuid4()
        )
        recorded = self.authorized_recording(child, reference, waveform())
        self.assertEqual(recorded.status, "succeeded")
        self.assertIsNotNone(recorded.result_ref)
        self.now += timedelta(seconds=2)
        uploaded = child.client.post(
            f"{SESSIONS}/{training.training_session_id}/attempts",
            json={
                "attemptId": str(reference.attempt_id),
                "itemId": str(item_id),
                "recordingId": recorded.result_ref,
                "activeIntervals": [{"startMs": 100, "endMs": 1300}],
            },
            headers=child.headers(str(reference.attempt_id)),
        )
        self.assertEqual(uploaded.status_code, 202, uploaded.text)
        result = uploaded.json()["data"]
        self.assertEqual((result["status"], result["score"]), ("unscored", None))


class RecordedCompletionTests(RecordedCompletionCase):
    def test_legacy_rule_does_not_treat_recording_processing_as_validation(self) -> None:
        course, (first, _) = self.course(optional_second=True)
        child, training = self.begin(course)
        self.recorded_attempt(child, training, first.item_id)
        operation = str(uuid4())
        result = child.client.post(
            f"{SESSIONS}/{training.training_session_id}/complete",
            json={
                "operationId": operation,
                "expectedRevision": 2,
                "endedAt": self.now.isoformat().replace("+00:00", "Z"),
            },
            headers=child.headers(operation),
        )
        self.assertEqual(result.status_code, 409, result.text)
        self.assertEqual(result.json()["error"]["code"], "TRAINING_INCOMPLETE")
        footprint = child.client.get(f"/api/v1/children/{child.child.child_id}/training-completions")
        self.assertEqual(footprint.status_code, 200, footprint.text)
        self.assertEqual(footprint.json()["data"]["completions"], [])

    def test_reviewed_recording_rule_creates_one_event_and_preserves_it_after_plan_withdrawal(self) -> None:
        course, (required, optional) = self.course(evidence="processed_recording", optional_second=True)
        task = self.assigned(course)
        child, training = self.begin(course, task)
        base = f"{SESSIONS}/{training.training_session_id}"
        self.recorded_attempt(child, training, required.item_id)
        skipped_id = str(uuid4())
        skipped = child.client.post(
            base + "/attempts",
            json={
                "attemptId": skipped_id,
                "itemId": str(optional.item_id),
                "action": "skip",
                "activeIntervals": [{"startMs": 1000, "endMs": 1850}],
            },
            headers=child.headers(skipped_id),
        )
        self.assertEqual(skipped.status_code, 202, skipped.text)
        equal_time = self.now.isoformat().replace("+00:00", "Z")
        op = str(uuid4())
        stale = child.client.post(
            base + "/complete",
            json={"operationId": op, "expectedRevision": 2, "endedAt": equal_time},
            headers=child.headers(op),
        )
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertEqual(stale.json()["error"]["code"], "REVISION_CONFLICT")

        gate = Barrier(2)

        def finish(key: str) -> Response:
            gate.wait(timeout=8)
            response: Response = child.client.post(
                base + "/complete",
                json={"operationId": key, "expectedRevision": 3, "endedAt": equal_time},
                headers=child.headers(key),
            )
            return response

        first_key, second_key = str(uuid4()), str(uuid4())
        with ThreadPoolExecutor(max_workers=2) as pool:
            left = pool.submit(finish, first_key)
            right = pool.submit(finish, second_key)
            results = (left.result(timeout=15), right.result(timeout=15))
        self.assertEqual([result.status_code for result in results], [200, 200], results[0].text)
        receipt = results[0].json()["data"]
        self.assertEqual(results[1].json()["data"], receipt)
        self.assertEqual(child.client.get(base + "/completion").json()["data"], receipt)
        self.assertEqual((receipt["taskStatus"], receipt["rewardStatus"]), ("completed", "unavailable"))
        self.assertEqual(
            receipt["summary"],
            {
                "completedItemCount": 1,
                "requiredItemCount": 1,
                "skippedItemCount": 1,
                "effectiveDurationMs": 1750,
                "consecutiveTrainingDays": 1,
                "completedOn": self.day.isoformat(),
            },
        )
        repeated = child.client.post(
            base + "/complete",
            json={"operationId": first_key, "expectedRevision": 3, "endedAt": equal_time},
            headers=child.headers(first_key),
        )
        self.assertEqual(repeated.json()["data"], receipt)
        changed = child.client.post(
            base + "/complete",
            json={"operationId": first_key, "expectedRevision": 4, "endedAt": equal_time},
            headers=child.headers(first_key),
        )
        self.assertEqual(changed.status_code, 409, changed.text)
        self.assertEqual(changed.json()["error"]["code"], "IDEMPOTENCY_MISMATCH")
        path = f"/api/v1/children/{child.child.child_id}"
        (done,) = child.client.get(path + "/task-instances").json()["data"]
        self.assertEqual((done["taskInstanceId"], done["completionEventId"]), (task, receipt["completionEventId"]))
        activities = child.client.get(path + "/training-completions")
        self.assertEqual(activities.status_code, 200, activities.text)
        before = activities.json()["data"]
        self.assertEqual(
            (before["completedToday"], before["consecutiveTrainingDays"], before["completions"]),
            (1, 1, [receipt]),
        )
        event_id = receipt["completionEventId"]
        with connect(self.settings) as conn:
            events = conn.execute(
                "SELECT event_id,event_type,resource_id,resource_version FROM product_outbox "
                "WHERE event_type IN ('training.completed','task.completed') AND child_id=?",
                (child.child.child_id,),
            ).fetchall()
            self.assertEqual(events, [(event_id, "task.completed", task, done["revision"])])
        self.verify_withdrawal_preserves_completion(child, equal_time, path, done, before)
        self.verify_erasure_removes_completion(event_id)

    def verify_withdrawal_preserves_completion(
        self, child: ChildFixture, equal_time: str, path: str, done: object, before: object
    ) -> None:
        plans = self.owner.client.get(self.child_plans).json()["data"]
        plan = next(row for row in plans if row["status"] == "active")
        withdrawn = self.owner.client.post(
            f"/api/v1/plan-versions/{plan['planVersionId']}/withdraw",
            json={"effectiveAt": equal_time, "expectedRevision": plan["revision"], "reason": "验证完成证据保留"},
            headers=self.owner.headers(),
        )
        self.assertEqual(withdrawn.status_code, 202, withdrawn.text)
        withdrawal = withdrawn.json()["data"]["withdrawalId"]
        deadline = monotonic() + 8
        while monotonic() < deadline:
            result = self.owner.client.get(f"/api/v1/plan-withdrawals/{withdrawal}")
            self.assertEqual(result.status_code, 200, result.text)
            fact = result.json()["data"]
            if fact["status"] == "succeeded":
                self.assertEqual(fact["withdrawnCount"], 3)
                break
            sleep(0.08)
        else:
            self.fail("未收到计划撤回的实际完成回执")
        self.assertEqual(child.client.get(path + "/task-instances").json()["data"], [done])
        self.assertEqual(child.client.get(path + "/training-completions").json()["data"], before)

    def verify_erasure_removes_completion(self, event_id: str) -> None:
        scope = {"childId": self.owner.child.child_id, "resourceTypes": ["child_profile"]}
        proof = issue_credential(self.settings, self.owner.actor_id, clock=lambda: self.now).credential
        verified = self.owner.client.post(
            f"{REQUESTS}/verification", json={**scope, "credential": proof}, headers=self.owner.headers()
        )
        self.assertEqual(verified.status_code, 201, verified.text)
        response = self.owner.client.post(
            REQUESTS,
            json={
                **scope,
                "reason": "验证已完成训练随整档处置",
                "guardianProofRef": verified.json()["data"]["guardianProofRef"],
            },
            headers=self.owner.headers(),
        )
        self.assertEqual(response.status_code, 202, response.text)
        job = UUID(response.json()["data"]["job"]["jobId"])
        self.assertEqual(wait_for_deletion(self, self.owner, job).status, "succeeded")
        with connect(self.settings) as conn:
            self.assertIsNone(
                conn.execute(
                    "SELECT 1 FROM product_training_completions WHERE completion_event_id=?", (event_id,)
                ).fetchone()
            )
            self.assertIsNone(conn.execute("SELECT 1 FROM product_outbox WHERE event_id=?", (event_id,)).fetchone())
