import os
from dataclasses import replace
from datetime import date, timedelta
from time import monotonic, sleep
from typing import TypedDict
from unittest.mock import patch
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from shenban.product.contents.models import AgeRange
from shenban.product.database import connect
from shenban.product.identity import issue_credential
from shenban.product.identity.models import IdentityResponse
from shenban.product.plans.models import PlanListReply, PlanVersion, PublicationReceipt, PublishPreview
from shenban.product.responses import ApiReply
from shenban.product.training_tasks.models import TaskInstance, TaskStatus
from tests.product.deletion_requests.support import REQUESTS, wait_for_deletion
from tests.product.plans.support import PlanCase


class WithdrawalBody(TypedDict):
    effectiveAt: str
    reason: str
    expectedRevision: int


class WithdrawalTests(PlanCase):
    def setUp(self) -> None:
        self.enterContext(patch.dict(os.environ, {"SHENBAN_SYNTHETIC_PLAN_PUBLISH": "1"}))
        super().setUp()

    def release(self, number: int = 71, *, delay: int = 0) -> tuple[PlanVersion, date]:
        today = self.now.astimezone(ZoneInfo("Asia/Shanghai")).date()
        book = self.training_book(number).model_copy(update={"age_range": AgeRange(min_years=5, max_years=12)})
        self.publish(book)
        task = self.task(book, name="早晨说一句问候")
        task["weekdayMask"], task["days"] = 127, 7
        body = self.plan_body(task)
        body["startDate"], body["endDate"] = today.isoformat(), (today + timedelta(days=4)).isoformat()
        draft_response = self.owner.client.post(self.child_plans, json=body, headers=self.owner.headers())
        self.assertEqual(draft_response.status_code, 201, draft_response.text)
        draft = ApiReply[PlanVersion].model_validate_json(draft_response.content).data
        path = f"/api/v1/plans/{draft.plan_id}"
        effective_on = (today + timedelta(days=delay)).isoformat()
        response = self.owner.client.get(path + "/publish-preview", params={"effectiveDate": effective_on})
        self.assertEqual(response.status_code, 200, response.text)
        preview = ApiReply[PublishPreview].model_validate_json(response.content).data
        published = self.owner.client.post(
            path + "/publish",
            json={
                "effectiveAt": preview.effective_at.isoformat().replace("+00:00", "Z"),
                "previewHash": preview.preview_hash,
                "expectedRevision": draft.revision,
            },
            headers=self.owner.headers(),
        )
        self.assertEqual(published.status_code, 201, published.text)
        receipt = ApiReply[PublicationReceipt].model_validate_json(published.content).data
        return self.version(str(receipt.plan_version_id)), today

    def version(self, version_id: str) -> PlanVersion:
        result = self.owner.client.get(self.child_plans)
        self.assertEqual(result.status_code, 200, result.text)
        return next(
            plan
            for plan in PlanListReply.model_validate_json(result.content).data
            if str(plan.plan_version_id) == version_id
        )

    def instances(self, day: date, status: TaskStatus | None = None) -> tuple[TaskInstance, ...]:
        parameters = {"date": day.isoformat()}
        if status is not None:
            parameters["status"] = status
        route = f"/api/v1/children/{self.owner.child.child_id}/task-instances"
        answer = self.owner.client.get(route, params=parameters)
        self.assertEqual(answer.status_code, 200, answer.text)
        return ApiReply[tuple[TaskInstance, ...]].model_validate_json(answer.content).data

    def prepare(self, release: PlanVersion, offset: timedelta = timedelta()) -> WithdrawalBody:
        return {
            "expectedRevision": release.revision,
            "effectiveAt": (self.now + offset).isoformat().replace("+00:00", "Z"),
            "reason": "调整本周的安排",
        }

    def refetch_session(self) -> None:
        temporary = issue_credential(self.settings, self.owner.actor_id, clock=lambda: self.now)
        login = self.owner.client.post("/api/v1/session/login", json={"credential": temporary.credential})
        self.assertEqual(login.status_code, 200, login.text)
        csrf = IdentityResponse.model_validate_json(login.content).meta.csrf_token
        self.owner = replace(self.owner, csrf=csrf)

    def wait_for_result(self, receipt: str, expected_status: str) -> None:
        deadline = monotonic() + 8
        while monotonic() < deadline:
            response = self.owner.client.get(f"/api/v1/plan-withdrawals/{receipt}")
            self.assertEqual(response.status_code, 200, response.text)
            status = response.json()["data"]["status"]
            if status != "queued":
                self.assertEqual(status, expected_status, response.text)
                return
            sleep(0.08)
        self.fail("撤回没有返回终态")

    def test_effective_at_cancels_only_future_scheduled_rows_and_keeps_evidence(self) -> None:
        release, day = self.release()
        future = day + timedelta(days=1)
        ongoing_day = day + timedelta(days=2)
        completed_day = day + timedelta(days=3)
        (ongoing,) = self.instances(ongoing_day)
        (completed,) = self.instances(completed_day)
        completion = str(uuid4())
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE product_training_task_instances SET status='in_progress',revision=2 WHERE task_instance_id=?",
                (str(ongoing.task_instance_id),),
            )
            connection.execute(
                "UPDATE product_training_task_instances SET status='completed',revision=3,completion_event_id=? "
                "WHERE task_instance_id=?",
                (completion, str(completed.task_instance_id)),
            )
        path = f"/api/v1/plan-versions/{release.plan_version_id}/withdraw"
        command = self.prepare(release, timedelta(days=1))
        operation = str(uuid4())
        response = self.owner.client.post(path, json=command, headers=self.owner.headers(operation))
        self.assertEqual(response.status_code, 202, response.text)
        withdrawal = response.json()["data"]["withdrawalId"]
        version_id = str(release.plan_version_id)
        self.assertEqual(self.version(version_id).status, "withdrawing")
        self.assertEqual(self.instances(future)[0].status, "scheduled")
        self.now += timedelta(days=1)
        self.refetch_session()
        self.wait_for_result(withdrawal, "succeeded")
        self.assertEqual(self.version(version_id).status, "withdrawn")
        self.assertEqual(self.instances(day)[0].status, "scheduled")
        self.assertEqual(self.instances(future), ())
        self.assertEqual(self.instances(future, "withdrawn")[0].plan_version_id, release.plan_version_id)
        (kept_ongoing,) = self.instances(ongoing_day)
        (kept_completed,) = self.instances(completed_day)
        self.assertEqual((kept_ongoing.task_instance_id, kept_ongoing.revision), (ongoing.task_instance_id, 2))
        self.assertEqual((kept_completed.task_instance_id, kept_completed.revision), (completed.task_instance_id, 3))
        self.assertEqual((kept_ongoing.status, kept_completed.status), ("in_progress", "completed"))
        self.assertEqual(str(kept_completed.completion_event_id), completion)
        current = self.owner.client.get(f"/api/v1/plan-withdrawals/{withdrawal}")
        self.assertEqual(current.json()["data"]["withdrawnCount"], 2)
        retried = self.owner.client.post(path, json=command, headers=self.owner.headers(operation))
        self.assertEqual(retried.status_code, 202, retried.text)
        self.assertEqual(retried.json()["data"]["withdrawalId"], withdrawal)

    def test_failed_execution_keeps_published_plan_and_a_new_request_affects_only_selected_version(self) -> None:
        chosen, today = self.release()
        future, _ = self.release(72, delay=1)
        (planned,) = self.instances(today)
        version = str(chosen.plan_version_id)
        self.assertEqual(planned.plan_version_id, chosen.plan_version_id)
        path = f"/api/v1/plan-versions/{version}/withdraw"
        command = self.prepare(chosen)
        wrong = self.owner.client.post(
            path, json={**command, "expectedRevision": chosen.revision + 1}, headers=self.owner.headers()
        )
        self.assertEqual(wrong.status_code, 409, wrong.text)
        blank = self.owner.client.post(path, json={**command, "reason": "　 "}, headers=self.owner.headers())
        self.assertEqual(blank.status_code, 422, blank.text)
        with connect(self.settings) as connection:
            connection.execute(
                "CREATE TRIGGER reject_withdrawal BEFORE UPDATE OF status ON product_training_task_instances "
                "WHEN NEW.status='withdrawn' BEGIN SELECT RAISE(ABORT,'forced write failure'); END"
            )
        operation = str(uuid4())
        queued = self.owner.client.post(path, json=command, headers=self.owner.headers(operation))
        self.assertEqual(queued.status_code, 202, queued.text)
        failed_id = queued.json()["data"]["withdrawalId"]
        self.wait_for_result(failed_id, "failed")
        self.assertEqual(self.version(version).status, "active")
        self.assertEqual(self.instances(today), (planned,))
        failure = self.owner.client.get(f"/api/v1/plan-withdrawals/{failed_id}").json()["data"]
        self.assertEqual((failure["failureCode"], failure["withdrawnCount"]), ("WITHDRAWAL_FAILED", None))
        replay = self.owner.client.post(path, json=command, headers=self.owner.headers(operation))
        self.assertEqual(replay.json()["data"]["withdrawalId"], failed_id)
        mismatch = self.owner.client.post(
            path, json={**command, "reason": "要求另一种调整"}, headers=self.owner.headers(operation)
        )
        self.assertEqual(mismatch.status_code, 409, mismatch.text)

        with connect(self.settings) as connection:
            connection.execute("DROP TRIGGER reject_withdrawal")
        new = self.owner.client.post(path, json=command, headers=self.owner.headers())
        self.assertEqual(new.status_code, 202, new.text)
        completed_id = new.json()["data"]["withdrawalId"]
        self.assertNotEqual(completed_id, failed_id)
        self.wait_for_result(completed_id, "succeeded")
        self.assertEqual(self.version(version).status, "withdrawn")
        self.assertEqual(self.instances(today), ())
        self.assertEqual(self.version(str(future.plan_version_id)).status, "published")
        self.now += timedelta(days=1)
        self.refetch_session()
        (next_schedule,) = self.instances(today + timedelta(days=1))
        self.assertEqual((next_schedule.plan_version_id, next_schedule.status), (future.plan_version_id, "scheduled"))
        scope = {"childId": self.owner.child.child_id, "resourceTypes": ["child_profile"]}
        proof = issue_credential(self.settings, self.owner.actor_id, clock=lambda: self.now).credential
        verified = self.owner.client.post(
            f"{REQUESTS}/verification", json={**scope, "credential": proof}, headers=self.owner.headers()
        )
        self.assertEqual(verified.status_code, 201, verified.text)
        erased = self.owner.client.post(
            REQUESTS,
            json={
                **scope,
                "reason": "核对撤回回执随儿童整档处置",
                "guardianProofRef": verified.json()["data"]["guardianProofRef"],
            },
            headers=self.owner.headers(),
        )
        self.assertEqual(erased.status_code, 202, erased.text)
        job = UUID(erased.json()["data"]["job"]["jobId"])
        self.assertEqual(wait_for_deletion(self, self.owner, job).status, "succeeded")
        for receipt_id in (failed_id, completed_id):
            answer = self.owner.client.get(f"/api/v1/plan-withdrawals/{receipt_id}")
            self.assertEqual(answer.status_code, 404, answer.text)
