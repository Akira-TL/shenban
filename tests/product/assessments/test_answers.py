from uuid import uuid4

from tests.product.assessments.support import ASSESSMENTS, AssessmentCase


class AssessmentAnswerTests(AssessmentCase):
    def test_an_unscored_observation_is_read_back_at_the_original_task_and_question(self) -> None:
        self.grant_assessment()
        scale = self.demonstration()
        assessment_id = self.create_task(scale)
        other_id = self.create_task(scale)
        detail = f"{ASSESSMENTS}/{assessment_id}"
        question_id = str(scale.questions[0].question_id)
        started = self.staff.client.post(
            f"{detail}/transition",
            json={"action": "start", "expectedRevision": 1},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(started.status_code, 200, started.text)
        saved = self.staff.client.put(
            f"{detail}/answers/{question_id}",
            json={"observation": "  需要先听示范。  ", "expectedRevision": 2},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        answer = {
            "assessmentId": assessment_id,
            "questionId": question_id,
            "observation": "需要先听示范。",
            "score": None,
            "recordingId": None,
            "revision": 1,
        }
        self.assertEqual(saved.json()["data"], {"answer": answer, "cursor": question_id, "assessmentRevision": 3})
        opened = self.staff.client.get(detail, headers=self.org_headers)
        self.assertEqual(opened.status_code, 200, opened.text)
        self.assertEqual(opened.json()["data"]["answers"], [answer])
        self.assertEqual(opened.json()["data"]["assessment"]["cursor"], question_id)
        self.assertIsNone(opened.json()["data"]["scoring"])
        other = self.staff.client.get(f"{ASSESSMENTS}/{other_id}", headers=self.org_headers)
        self.assertEqual(other.json()["data"]["answers"], [])

    def test_required_answer_and_cancel_state_remain_authoritative_across_retries(self) -> None:
        self.grant_assessment()
        scale = self.demonstration()
        assessment_id = self.create_task(scale)
        detail = f"{ASSESSMENTS}/{assessment_id}"
        first, second = (str(question.question_id) for question in scale.questions)
        destination = f"{detail}/answers/{first}"
        changed = self.staff.client.post(
            f"{detail}/transition",
            json={"action": "start", "expectedRevision": 1},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(changed.status_code, 200, changed.text)
        for invalid_input, field in (({"advance": True}, "observation"), ({"score": 2}, "score")):
            refused = self.staff.client.put(
                destination, json={"expectedRevision": 2, **invalid_input}, headers=self.staff.headers(self.org_id)
            )
            self.assertEqual(refused.status_code, 422, refused.text)
            self.assertEqual(refused.json()["error"]["fieldErrors"][0]["field"], field)
        bogus = self.staff.client.put(
            f"{detail}/answers/{uuid4()}",
            json={"observation": "无对应题", "expectedRevision": 2},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(bogus.status_code, 404, bogus.text)
        record = self.staff.client.get(detail, headers=self.org_headers).json()["data"]
        self.assertEqual(record["answers"], [])
        self.assertEqual((record["assessment"]["revision"], record["assessment"]["cursor"]), (2, first))

        key = self.staff.headers(self.org_id)
        body = {"observation": "应答前稍作停顿。", "advance": True, "expectedRevision": 2}
        saved = self.staff.client.put(destination, json=body, headers=key)
        self.assertEqual(saved.status_code, 200, saved.text)
        result = saved.json()["data"]
        self.assertEqual((result["assessmentRevision"], result["cursor"]), (3, second))
        for action, revision in (("pause", 3), ("resume", 4)):
            changed = self.staff.client.post(
                f"{detail}/transition",
                json={"action": action, "expectedRevision": revision},
                headers=self.staff.headers(self.org_id),
            )
            self.assertEqual(changed.status_code, 200, changed.text)
        back = self.staff.client.get(detail, headers=self.org_headers).json()["data"]
        self.assertEqual(back["assessment"]["cursor"], second)
        self.assertEqual(back["answers"], [result["answer"]])
        self.assertEqual(self.staff.client.put(destination, json=body, headers=key).json()["data"], result)
        reused = self.staff.client.put(destination, json={**body, "observation": "其他内容"}, headers=key)
        self.assertEqual(reused.status_code, 409, reused.text)
        self.assertEqual(reused.json()["error"]["code"], "IDEMPOTENCY_MISMATCH")

        stopped = self.staff.client.post(
            f"{detail}/transition",
            json={"action": "cancel", "reason": "调整安排", "expectedRevision": 5},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(stopped.status_code, 200, stopped.text)
        late = self.staff.client.put(
            f"{detail}/answers/{second}",
            json={"observation": "终态后的输入", "expectedRevision": 6},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(late.status_code, 409, late.text)
        self.assertEqual(late.json()["error"]["code"], "STATE_TRANSITION_INVALID")
        self.assertEqual(
            self.staff.client.get(detail, headers=self.org_headers).json()["data"]["answers"], [result["answer"]]
        )
