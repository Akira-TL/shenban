from datetime import timedelta
from uuid import uuid4

from tests.product.assessments.support import ASSESSMENTS, AssessmentCase


class AssessmentTaskTests(AssessmentCase):
    def test_two_assessments_use_their_own_approved_versions_and_can_be_read_again(self) -> None:
        self.grant_assessment()
        child_id = self.family.child.child_id
        choices = f"{ASSESSMENTS}/scales"
        self.assertEqual(
            self.staff.client.get(choices, params={"childId": child_id}, headers=self.org_headers).json()["data"], []
        )
        first_scale = self.demonstration("articulation")
        second_scale = self.demonstration("expression_social")
        choices_response = self.staff.client.get(choices, params={"childId": child_id}, headers=self.org_headers)
        self.assertEqual(choices_response.status_code, 200, choices_response.text)
        self.assertEqual(
            {(scale["type"], scale["kind"], scale["scaleVersionId"]) for scale in choices_response.json()["data"]},
            {
                ("articulation", "demonstration", str(first_scale.scale_version_id)),
                ("expression_social", "demonstration", str(second_scale.scale_version_id)),
            },
        )
        body = {
            "childId": child_id,
            "type": "articulation",
            "scaleVersionId": str(first_scale.scale_version_id),
            "reason": "  用不同的任务恢复进度  ",
        }
        for edition, status in (
            ({"scaleVersionId": str(second_scale.scale_version_id)}, 404),
            ({"scaleVersionId": str(uuid4())}, 404),
            ({"reason": "  "}, 422),
        ):
            denied = self.staff.client.post(
                ASSESSMENTS, json={**body, **edition}, headers=self.staff.headers(self.org_id)
            )
            self.assertEqual(denied.status_code, status, denied.text)
        key = self.staff.headers(self.org_id)
        created = self.staff.client.post(ASSESSMENTS, json=body, headers=key)
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(created.headers["cache-control"], "no-store")
        first = created.json()["data"]
        self.assertEqual((first["reason"], first["status"], first["revision"]), ("用不同的任务恢复进度", "pending", 1))
        prior = self.staff.client.post(ASSESSMENTS, json=body, headers=key)
        self.assertEqual(prior.status_code, 201, prior.text)
        self.assertEqual(prior.json()["data"], first)
        mismatch = self.staff.client.post(ASSESSMENTS, json={**body, "reason": "改变原因"}, headers=key)
        self.assertEqual(mismatch.status_code, 409, mismatch.text)
        self.assertEqual(mismatch.json()["error"]["code"], "IDEMPOTENCY_MISMATCH")
        self.now += timedelta(seconds=1)
        other_id = self.create_task(second_scale)
        self.assertNotEqual(first["assessmentId"], other_id)

        for task_id, scale in ((first["assessmentId"], first_scale), (other_id, second_scale)):
            details = self.staff.client.get(f"{ASSESSMENTS}/{task_id}", headers=self.org_headers)
            self.assertEqual(details.status_code, 200, details.text)
            self.assertEqual(details.json()["data"]["scaleSnapshot"], scale.model_dump(mode="json", by_alias=True))
            self.assertEqual(details.json()["data"]["answers"], [])
            self.assertEqual(details.json()["data"]["assessment"]["cursor"], str(scale.questions[0].question_id))

        initial = self.staff.client.get(ASSESSMENTS, params={"childId": child_id, "limit": 1}, headers=self.org_headers)
        self.assertEqual(initial.json()["data"][0]["assessmentId"], other_id)
        cursor = initial.json()["meta"]["nextCursor"]
        self.assertTrue(initial.json()["meta"]["hasMore"])
        following = self.staff.client.get(
            ASSESSMENTS, params={"childId": child_id, "cursor": cursor, "limit": 1}, headers=self.org_headers
        )
        self.assertEqual(following.status_code, 200, following.text)
        self.assertEqual(following.json()["data"], [first])
        self.assertFalse(following.json()["meta"]["hasMore"])
        mismatch_page = self.staff.client.get(
            ASSESSMENTS, params={"childId": child_id, "status": "completed", "cursor": cursor}, headers=self.org_headers
        )
        self.assertEqual(mismatch_page.status_code, 422, mismatch_page.text)
        completed = self.staff.client.get(
            ASSESSMENTS, params={"childId": child_id, "status": "completed"}, headers=self.org_headers
        )
        self.assertEqual(completed.json()["data"], [])

    def test_cancel_preserves_reason_and_terminal_state_after_old_requests_and_refresh(self) -> None:
        self.grant_assessment()
        assessment_id = self.create_task(self.demonstration())
        detail = f"{ASSESSMENTS}/{assessment_id}"
        transition = detail + "/transition"
        first_key = self.staff.headers(self.org_id)
        for action, revision, status, headers in (
            ("start", 1, "in_progress", first_key),
            ("pause", 2, "paused", self.staff.headers(self.org_id)),
            ("resume", 3, "in_progress", self.staff.headers(self.org_id)),
        ):
            changed = self.staff.client.post(
                transition, json={"action": action, "expectedRevision": revision}, headers=headers
            )
            self.assertEqual(changed.status_code, 200, changed.text)
            self.assertEqual(
                (changed.json()["data"]["status"], changed.json()["data"]["revision"]), (status, revision + 1)
            )
            refreshed = self.staff.client.get(detail, headers=self.org_headers).json()["data"]
            self.assertEqual(refreshed["assessment"], changed.json()["data"])
            self.assertEqual(refreshed["answers"], [])

        no_reason = self.staff.client.post(
            transition, json={"action": "cancel", "expectedRevision": 4}, headers=self.staff.headers(self.org_id)
        )
        self.assertEqual(no_reason.status_code, 422, no_reason.text)
        cancelled = self.staff.client.post(
            transition,
            json={"action": "cancel", "expectedRevision": 4, "reason": "  调整安排  "},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        preserved = cancelled.json()["data"]
        self.assertEqual(
            (preserved["status"], preserved["cancelReason"], preserved["revision"]), ("cancelled", "调整安排", 5)
        )

        for revision, code in ((4, "REVISION_CONFLICT"), (5, "STATE_TRANSITION_INVALID")):
            denied = self.staff.client.post(
                transition,
                json={"action": "resume", "expectedRevision": revision},
                headers=self.staff.headers(self.org_id),
            )
            self.assertEqual(denied.status_code, 409, denied.text)
            self.assertEqual(denied.json()["error"]["code"], code)
            self.assertEqual(denied.json()["error"]["currentRevision"], 5)
        old = self.staff.client.post(transition, json={"action": "start", "expectedRevision": 1}, headers=first_key)
        self.assertEqual(old.status_code, 200, old.text)
        self.assertEqual(old.json()["data"]["revision"], 2)
        refreshed = self.staff.client.get(detail, headers=self.org_headers).json()["data"]
        self.assertEqual(refreshed["assessment"], preserved)

    def test_expired_scale_leaves_task_history_but_rejects_resumption_and_withholds_questions(self) -> None:
        self.grant_assessment()
        assessment_id = self.create_task(self.demonstration(expires_at=self.now + timedelta(minutes=1)))
        detail = f"{ASSESSMENTS}/{assessment_id}"
        transition = detail + "/transition"
        for action, revision in (("start", 1), ("pause", 2)):
            checked = self.staff.client.post(
                transition,
                json={"action": action, "expectedRevision": revision},
                headers=self.staff.headers(self.org_id),
            )
            self.assertEqual(checked.status_code, 200, checked.text)
        self.now += timedelta(minutes=1)
        unavailable = self.staff.client.get(detail, headers=self.org_headers)
        self.assertEqual(unavailable.status_code, 200, unavailable.text)
        self.assertEqual(unavailable.json()["data"]["assessment"]["status"], "paused")
        self.assertFalse(unavailable.json()["data"]["scaleAvailable"])
        self.assertIsNone(unavailable.json()["data"]["scaleSnapshot"])
        resume = self.staff.client.post(
            transition, json={"action": "resume", "expectedRevision": 3}, headers=self.staff.headers(self.org_id)
        )
        self.assertEqual(resume.status_code, 410, resume.text)
        self.assertEqual(
            self.staff.client.get(detail, headers=self.org_headers).json()["data"], unavailable.json()["data"]
        )
        stop = self.staff.client.post(
            transition,
            json={"action": "cancel", "expectedRevision": 3, "reason": "量表审核已到期"},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(stop.status_code, 200, stop.text)
