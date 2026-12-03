from unittest import TestCase
from uuid import uuid4

from shenban.product.assessment_scales.models import ScaleAggregation, ScaleScoring
from shenban.product.assessments.completion import calculate
from shenban.product.assessments.models import AssessmentAnswer
from shenban.product.errors import ProductError
from tests.product.assessments.support import ASSESSMENTS, AssessmentCase


class AssessmentAggregationTests(TestCase):
    def test_formal_aggregation_requires_executable_rules_and_counts_only_scores(self) -> None:
        identity = uuid4()
        answers = tuple(
            AssessmentAnswer(
                assessment_id=identity,
                question_id=uuid4(),
                score=score,
                observation="有独立的观察文字",
                recording_id=None,
                revision=1,
            )
            for score in (0, 1, 3, None)
        )
        rule = ScaleScoring(
            min_score=0,
            max_score=3,
            instructions="工程验证的分数范围",
            missing_answer_policy="工程验证的可选题规则",
            minimum_sample_count=3,
            interpretation_limits="仅验证汇总程序",
        )
        with self.assertRaises(ProductError) as missing:
            calculate(answers, 4, rule)
        self.assertEqual(missing.exception.code, "ASSESSMENT_RULE_UNAVAILABLE")
        sample = rule.model_copy(update={"aggregation": ScaleAggregation(method="mean", missing_optional="exclude")})
        average = calculate(answers, 4, sample)
        self.assertEqual((average.numerator, average.denominator, average.sample_count), (4, 3, 3))
        total = sample.model_copy(update={"aggregation": ScaleAggregation(method="sum", missing_optional="exclude")})
        summed = calculate(answers, 4, total)
        self.assertEqual((summed.numerator, summed.denominator, summed.sample_count), (4, 1, 3))
        full = sample.model_copy(update={"aggregation": ScaleAggregation(method="mean", missing_optional="reject")})
        with self.assertRaises(ProductError) as incomplete:
            calculate(answers, 4, full)
        self.assertEqual(incomplete.exception.code, "ASSESSMENT_INCOMPLETE")


class AssessmentCompletionTests(AssessmentCase):
    def test_completion_checks_required_answers_and_persists_an_unscored_terminal_result(self) -> None:
        self.grant_assessment()
        scale = self.demonstration("expression_social")
        assessment_id = self.create_task(scale)
        detail = f"{ASSESSMENTS}/{assessment_id}"
        started = self.staff.client.post(
            f"{detail}/transition",
            json={"action": "start", "expectedRevision": 1},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(started.status_code, 200, started.text)
        premature = self.staff.client.post(
            f"{detail}/complete",
            json={"expectedRevision": 2},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(premature.status_code, 422, premature.text)
        self.assertEqual(premature.json()["error"]["code"], "ASSESSMENT_INCOMPLETE")
        unchanged = self.staff.client.get(detail, headers=self.org_headers).json()["data"]
        self.assertEqual((unchanged["assessment"]["status"], unchanged["assessment"]["revision"]), ("in_progress", 2))
        self.assertEqual(unchanged["answers"], [])

        observation = ("需要准备时间。", "会主动观察对方后再应答。")
        for index, question in enumerate(scale.questions):
            body: dict[str, bool | int | str] = {"expectedRevision": index + 2, "advance": True}
            if question.required:
                body["observation"] = observation[index]
            saved = self.staff.client.put(
                f"{detail}/answers/{question.question_id}", json=body, headers=self.staff.headers(self.org_id)
            )
            self.assertEqual(saved.status_code, 200, saved.text)
            if not question.required:
                self.assertIsNone(saved.json()["data"]["answer"])
                self.assertIsNone(saved.json()["data"]["cursor"])

        key = self.staff.headers(self.org_id)
        command = {"expectedRevision": 5}
        completed = self.staff.client.post(f"{detail}/complete", json=command, headers=key)
        self.assertEqual(completed.status_code, 200, completed.text)
        result = {"assessmentStatus": "completed", "reportDraftId": None, "assessmentRevision": 6}
        self.assertEqual(completed.json()["data"], result)
        repeated = self.staff.client.post(f"{detail}/complete", json=command, headers=key)
        self.assertEqual(repeated.status_code, 200, repeated.text)
        self.assertEqual(repeated.json()["data"], result)
        final = self.staff.client.get(detail, headers=self.org_headers).json()["data"]
        self.assertEqual((final["assessment"]["status"], final["assessment"]["revision"]), ("completed", 6))
        self.assertIsNone(final["assessment"]["reportId"])
        self.assertEqual({item["observation"] for item in final["answers"]}, set(observation))
        self.assertTrue(all(item["score"] is None for item in final["answers"]))

        late = self.staff.client.put(
            f"{detail}/answers/{scale.questions[0].question_id}",
            json={"observation": "不应改写已完成作答", "expectedRevision": 6},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(late.status_code, 409, late.text)
        resumed = self.staff.client.post(
            f"{detail}/transition",
            json={"action": "resume", "expectedRevision": 6},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(resumed.status_code, 409, resumed.text)
        self.assertEqual(self.staff.client.get(detail, headers=self.org_headers).json()["data"], final)
