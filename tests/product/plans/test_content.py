from datetime import timedelta

from shenban.product.contents.package import Withdrawal
from tests.product.plans.support import PlanCase


class PlanContentTests(PlanCase):
    def test_exact_version_requires_approved_policy_origin_and_a_current_license(self) -> None:
        older = self.training_book(101)
        latest = self.training_book(102, content_id=older.content_id, version=2)
        for book in (older, latest):
            self.publish(book)
        assert older.completion_policy is not None and latest.completion_policy is not None

        staged = self.training_book(103)
        self.importer.stage(self.package_path(staged))
        missing_policy = self.book(104)
        self.publish(missing_policy)
        other_origin = self.training_book(105, origin="real")
        staged_real = self.importer.stage(self.package_path(other_origin))
        real_license = self.approval(staged_real).model_copy(update={"data_origin": "real"})
        self.importer.publish(self.approval_path(real_license))
        short_lived = self.training_book(106)
        staged_short = self.importer.stage(self.package_path(short_lived))
        brief_license = self.approval(staged_short).model_copy(update={"expires_at": self.now + timedelta(minutes=1)})
        self.importer.publish(self.approval_path(brief_license))
        self.now += timedelta(minutes=1)

        different_rule = self.task(older)
        different_rule["completionPolicyId"] = str(latest.completion_policy.completion_policy_id)
        for task, code in (
            (different_rule, 422),
            (self.task(staged), 404),
            (self.task(missing_policy), 422),
            (self.task(other_origin), 404),
            (self.task(short_lived), 410),
        ):
            with self.subTest(task=task):
                response = self.owner.client.post(
                    self.child_plans, json=self.plan_body(task), headers=self.owner.headers()
                )
                self.assertEqual(response.status_code, code, response.text)
        self.assertEqual(self.owner.client.get(self.child_plans).json()["data"], [])

        body = self.plan_body(self.task(older))
        headers = self.owner.headers()
        created = self.owner.client.post(self.child_plans, json=body, headers=headers)
        self.assertEqual(created.status_code, 201, created.text)
        before = created.json()["data"]
        (selected,) = before["tasks"]
        self.assertEqual(
            (selected["contentVersionId"], selected["completionPolicyId"]),
            (str(older.version_id), str(older.completion_policy.completion_policy_id)),
        )
        self.importer.withdraw(
            Withdrawal(version_id=older.version_id, withdrawn_by=self.reviewer, reason="测试许可停止")
        )
        url = f"/api/v1/plans/{before['planId']}/draft"
        replacement = self.owner.client.put(url, json=self.replacement(1, selected), headers=self.owner.headers())
        self.assertEqual(replacement.status_code, 410, replacement.text)
        self.assertEqual(self.owner.client.get(self.child_plans).json()["data"], [before])
        replay = self.owner.client.post(self.child_plans, json=body, headers=headers)
        self.assertEqual((replay.status_code, replay.json()["data"]), (201, before))
