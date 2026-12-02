from uuid import uuid4

from tests.product.plans.support import PlanCase


class PlanValidationTests(PlanCase):
    def test_invalid_draft_inputs_and_headers_identify_the_field_without_saving(self) -> None:
        book = self.training_book(111)
        self.publish(book)
        task = self.task(book)
        body = self.plan_body(task)
        cases = (
            ("goal", {**body, "goal": "   "}),
            ("goal", {**body, "goal": "练" * 2001}),
            ("startDate", {**body, "startDate": 1796169600}),
            ("endDate", {**body, "endDate": "2026-12-01"}),
            ("timezone", {**body, "timezone": "Europe/Unknown"}),
            ("tasks.0.name", {**body, "tasks": [{**task, "name": "练" * 41}]}),
            ("tasks.0.days", {**body, "tasks": [{**task, "days": 4}]}),
            ("tasks.0.weekdayMask", {**body, "tasks": [{**task, "weekdayMask": 128}]}),
            ("tasks.0.minutesPerDay", {**body, "tasks": [{**task, "minutesPerDay": True}]}),
            ("tasks.0.minutesPerDay", {**body, "tasks": [{**task, "minutesPerDay": "5"}]}),
            ("tasks.0.planTaskId", {**body, "tasks": [{**task, "planTaskId": str(uuid4())}]}),
        )
        for field, invalid in cases:
            with self.subTest(field=field):
                response = self.owner.client.post(self.child_plans, json=invalid, headers=self.owner.headers())
                self.assertEqual(response.status_code, 422, response.text)
                error = response.json()["error"]
                self.assertEqual(error["code"], "VALIDATION_FAILED")
                self.assertIn(field, [value["field"] for value in error["fieldErrors"]])

        headers = {"X-CSRF-Token": self.owner.csrf}
        for invalid_headers in (
            headers,
            {**headers, "Idempotency-Key": "invalid-key"},
            [*headers.items(), ("Idempotency-Key", str(uuid4())), ("Idempotency-Key", str(uuid4()))],
        ):
            response = self.owner.client.post(self.child_plans, json=body, headers=invalid_headers)
            self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.owner.client.get(self.child_plans).json()["data"], [])

        saved = self.owner.client.post(self.child_plans, json=body, headers=self.owner.headers())
        self.assertEqual(saved.status_code, 201, saved.text)
        path = f"/api/v1/plans/{saved.json()['data']['planId']}/draft"
        attempted = self.owner.client.put(
            path, json={**self.replacement(1), "expectedRevision": True}, headers=self.owner.headers()
        )
        self.assertEqual(attempted.status_code, 422, attempted.text)
        first_task = saved.json()["data"]["tasks"][0]
        duplicate = self.owner.client.put(
            path, json=self.replacement(1, first_task, first_task), headers=self.owner.headers()
        )
        self.assertEqual(duplicate.status_code, 422, duplicate.text)
        self.assertEqual(duplicate.json()["error"]["fieldErrors"][0]["field"], "tasks")
        self.assertEqual(self.owner.client.get(self.child_plans).json()["data"], [saved.json()["data"]])
