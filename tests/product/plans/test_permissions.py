import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from time import monotonic, sleep
from typing import Literal
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from httpx import Response

from shenban.product.children.models import ConsentView
from shenban.product.database import connect
from shenban.product.grants.models import GrantScope, GrantView, SaveGrant
from shenban.product.identity.store import IdentityStore
from shenban.product.responses import ApiReply
from tests.product.grants.test_person_organization_change import PersonOrganizationChangeCase
from tests.product.plans.support import PlanRouteCase
from tests.product.support import ChildFixture
from tests.product.training_tasks.support import insert_published, published_plan


class PlanPermissionTests(PlanRouteCase, PersonOrganizationChangeCase):
    def save_org_grant(
        self,
        owner: ChildFixture,
        scopes: tuple[GrantScope, ...],
        revision: int,
        status: Literal["configured", "active", "revoked"],
    ) -> GrantView:
        path = f"/api/v1/children/{owner.child.child_id}"
        listed = owner.client.get(f"{path}/consents")
        self.assertEqual(listed.status_code, 200, listed.text)
        consents = ApiReply[tuple[ConsentView, ...]].model_validate_json(listed.content).data
        service = next(item for item in consents if item.purpose == "service")
        body = SaveGrant(
            subject_type="organization",
            scopes=scopes,
            purposes=("service",),
            consent_id=UUID(service.consent_id),
            expires_at=self.now + timedelta(hours=2),
            status=status,
            expected_revision=revision,
            confirm_plan_write=status == "active" and "plan.write" in scopes,
        )
        response = owner.client.put(
            f"{path}/grants/{self.org_id}", json=body.model_dump(mode="json", by_alias=True), headers=owner.headers()
        )
        self.assertEqual(response.status_code, 200, response.text)
        return ApiReply[GrantView].model_validate_json(response.content).data

    def therapist_headers(self) -> dict[str, str]:
        return {
            "X-Organization-ID": self.org_id,
            "X-CSRF-Token": self.receiver_csrf,
            "Idempotency-Key": str(uuid4()),
        }

    def test_each_role_competes_on_one_draft_and_a_replay_rechecks_current_grant(self) -> None:
        other_org = self.prepare_organizations(self.now + timedelta(days=1))
        actions: tuple[GrantScope, ...] = ("plan.read", "plan.write")
        self.join(self.org_id, actions)
        self.join(other_org, actions)
        owner = self.registered_child()
        plans = f"/api/v1/children/{owner.child.child_id}/plans"
        scopes: tuple[GrantScope, ...] = ("plan.write",)
        grant = self.save_org_grant(owner, scopes, 0, "configured")
        self.assertEqual(self.receiver.get(plans, headers=self.therapist_headers()).status_code, 403)
        self.assertEqual(
            self.receiver.post(plans, json=self.plan_body(), headers=self.therapist_headers()).status_code, 403
        )
        grant = self.save_org_grant(owner, scopes, grant.revision, "active")
        for headers in ({}, {"X-Organization-ID": other_org}):
            self.assertEqual(self.receiver.get(plans, headers=headers).status_code, 403)
        allowed = self.receiver.get(plans, headers=self.therapist_headers())
        self.assertEqual(allowed.status_code, 200, allowed.text)
        context = allowed.json()["meta"]["context"]
        self.assertEqual((context["canEdit"], context["source"]), (True, "therapist"))

        gate = Barrier(2)

        def create(client: TestClient, headers: dict[str, str]) -> Response:
            gate.wait(timeout=10)
            response: object = client.post(plans, json=self.plan_body(), headers=headers)
            assert isinstance(response, Response)
            return response

        with ThreadPoolExecutor(max_workers=2) as executor:
            parent = executor.submit(create, owner.client, owner.headers())
            therapist = executor.submit(create, self.receiver, self.therapist_headers())
            attempts = (parent.result(), therapist.result())
        self.assertEqual(sorted(item.status_code for item in attempts), [201, 409])
        draft = next(item.json()["data"] for item in attempts if item.status_code == 201)
        draft_url = f"/api/v1/plans/{draft['planId']}/draft"

        def update(client: TestClient, headers: dict[str, str], goal: str) -> Response:
            gate.wait(timeout=10)
            response: object = client.put(draft_url, json=self.replacement(1, goal=goal), headers=headers)
            assert isinstance(response, Response)
            return response

        with ThreadPoolExecutor(max_workers=2) as executor:
            parent = executor.submit(update, owner.client, owner.headers(), "家庭调整")
            therapist = executor.submit(update, self.receiver, self.therapist_headers(), "专业调整")
            attempts = (parent.result(), therapist.result())
        self.assertEqual(sorted(item.status_code for item in attempts), [200, 409])
        conflict = next(item.json()["error"] for item in attempts if item.status_code == 409)
        self.assertEqual((conflict["code"], conflict["currentRevision"]), ("REVISION_CONFLICT", 2))
        winning = next(item.json()["data"] for item in attempts if item.status_code == 200)
        self.assertEqual(owner.client.get(plans).json()["data"], [winning])

        specialist = self.therapist_headers()
        edit = self.replacement(2, goal="专业练习目标")
        response = self.receiver.put(draft_url, json=edit, headers=specialist)
        self.assertEqual(response.status_code, 200, response.text)
        original = response.json()["data"]
        self.assertEqual(
            (original["source"], original["authorId"], original["revision"]), ("therapist", self.recipient.user_id, 3)
        )
        grant = self.save_org_grant(owner, scopes, grant.revision, "revoked")
        self.assertEqual(self.receiver.get(plans, headers=specialist).status_code, 403)
        self.assertEqual(self.receiver.put(draft_url, json=edit, headers=specialist).status_code, 403)
        newer = owner.client.put(draft_url, json=self.replacement(3), headers=owner.headers())
        self.assertEqual(newer.status_code, 200, newer.text)

        read_scopes: tuple[GrantScope, ...] = ("plan.read",)
        grant = self.save_org_grant(owner, read_scopes, grant.revision, "configured")
        grant = self.save_org_grant(owner, read_scopes, grant.revision, "active")
        current = self.receiver.get(plans, headers=specialist)
        self.assertEqual(current.status_code, 200, current.text)
        context = current.json()["meta"]["context"]
        self.assertEqual((context["canEdit"], context["source"]), (False, None))
        self.assertEqual(self.receiver.put(draft_url, json=edit, headers=specialist).status_code, 403)

        grant = self.save_org_grant(owner, scopes, grant.revision, "configured")
        self.assertEqual(self.receiver.put(draft_url, json=edit, headers=specialist).status_code, 403)
        self.save_org_grant(owner, scopes, grant.revision, "active")
        replay = self.receiver.put(draft_url, json=edit, headers=specialist)
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertEqual(replay.json()["data"], original)
        self.assertEqual(replay.json()["meta"]["operationId"], specialist["Idempotency-Key"])
        self.assertEqual(replay.json()["meta"]["revision"], 3)
        self.assertEqual(owner.client.get(plans).json()["data"], [newer.json()["data"]])

        audit = self.sender.get(
            "/api/v1/audit-events",
            params={"resourceId": draft["planId"]},
            headers={"X-Organization-ID": self.org_id},
        )
        self.assertEqual(audit.status_code, 200, audit.text)
        events = audit.json()["data"]
        [event] = [item for item in events if item["requestId"] == response.headers["X-Request-ID"]]
        self.assertEqual(
            (event["actorId"], event["orgId"], event["childId"], event["action"], event["diff"]["revision"]),
            (self.recipient.user_id, self.org_id, owner.child.child_id, "plan.draft.updated", 3),
        )
        self.assertNotIn("专业练习目标", audit.text)
        self.assertNotIn(replay.headers["X-Request-ID"], {item["requestId"] for item in events})

    def test_explicit_organization_never_inherits_authority_from_the_same_guardian(self) -> None:
        owner = self.registered_child()
        self.prepare_organizations(self.now + timedelta(days=1))
        self.recipient = IdentityStore(self.settings).issue(owner.actor_id, self.now)
        self.receiver, self.receiver_csrf = self.login(self.recipient)
        self.join(self.org_id, ("plan.write",))
        path = f"/api/v1/children/{owner.child.child_id}/plans"
        grant_headers = self.therapist_headers()
        family = self.receiver.get(path)
        self.assertEqual(family.status_code, 200, family.text)
        self.assertEqual(family.json()["meta"]["context"]["source"], "guardian")
        self.assertEqual(self.receiver.get(path, headers=grant_headers).status_code, 403)
        denied = self.receiver.post(path, json=self.plan_body(), headers=grant_headers)
        self.assertEqual(denied.status_code, 403, denied.text)

        scopes: tuple[GrantScope, ...] = ("plan.write",)
        grant = self.save_org_grant(owner, scopes, 0, "configured")
        self.save_org_grant(owner, scopes, grant.revision, "active")
        saved = self.receiver.post(path, json=self.plan_body(), headers=grant_headers)
        self.assertEqual(saved.status_code, 201, saved.text)
        plan = saved.json()["data"]
        self.assertEqual((plan["authorId"], plan["source"]), (owner.actor_id, "therapist"))
        family_headers = {key: value for key, value in grant_headers.items() if key != "X-Organization-ID"}
        mismatched = self.receiver.post(path, json=self.plan_body(), headers=family_headers)
        self.assertEqual((mismatched.status_code, mismatched.json()["error"]["code"]), (409, "IDEMPOTENCY_MISMATCH"))

    def test_restricted_child_and_other_family_cannot_access_adult_plan_routes(self) -> None:
        owner, other = self.registered_child(), self.registered_child()
        path = f"/api/v1/children/{owner.child.child_id}/plans"
        saved = owner.client.post(path, json=self.plan_body(), headers=owner.headers())
        self.assertEqual(saved.status_code, 201, saved.text)
        draft = f"/api/v1/plans/{saved.json()['data']['planId']}/draft"
        self.assertEqual(other.client.get(path).status_code, 403)
        self.assertEqual(other.client.post(path, json=self.plan_body(), headers=other.headers()).status_code, 403)
        self.assertEqual(other.client.put(draft, json=self.replacement(1), headers=other.headers()).status_code, 403)
        restricted = owner.client.post(
            "/api/v1/session/child", json={"childId": owner.child.child_id, "confirmed": True}, headers=owner.headers()
        )
        self.assertEqual(restricted.status_code, 200, restricted.text)
        headers = {"X-CSRF-Token": restricted.json()["meta"]["csrfToken"], "Idempotency-Key": str(uuid4())}
        self.assertEqual(owner.client.get(path).status_code, 403)
        self.assertEqual(owner.client.post(path, json=self.plan_body(), headers=headers).status_code, 403)
        self.assertEqual(owner.client.put(draft, json=self.replacement(1), headers=headers).status_code, 403)

    def test_async_withdrawal_rechecks_the_exact_org_grant_before_executing(self) -> None:
        self.enterContext(patch.dict(os.environ, {"SHENBAN_SYNTHETIC_PLAN_PUBLISH": "1"}))
        self.prepare_organizations(self.now + timedelta(days=1))
        self.join(self.org_id, ("plan.read", "plan.write"))
        owner = self.registered_child()
        day = self.now.date()
        plan = published_plan(UUID(owner.child.child_id), day, day + timedelta(days=3), author_id=UUID(owner.actor_id))
        with connect(self.settings) as connection:
            insert_published(connection, plan, self.now)
        scopes: tuple[GrantScope, ...] = ("plan.read", "plan.write")
        grant = self.save_org_grant(owner, scopes, 0, "configured")
        grant = self.save_org_grant(owner, scopes, grant.revision, "active")
        effective_at = self.now + timedelta(minutes=1)
        command = {
            "effectiveAt": effective_at.isoformat().replace("+00:00", "Z"),
            "reason": "调整训练安排",
            "expectedRevision": 1,
        }
        path = f"/api/v1/plan-versions/{plan.plan_version_id}/withdraw"
        headers = self.therapist_headers()
        accepted = self.receiver.post(path, json=command, headers=headers)
        self.assertEqual(accepted.status_code, 202, accepted.text)
        receipt = accepted.json()["data"]["withdrawalId"]
        url = f"/api/v1/plan-withdrawals/{receipt}"
        self.assertEqual(self.receiver.get(url, headers=headers).json()["data"]["status"], "queued")

        self.save_org_grant(owner, scopes, grant.revision, "revoked")
        self.assertEqual(self.receiver.get(url, headers=headers).status_code, 403)
        self.assertEqual(self.receiver.post(path, json=command, headers=headers).status_code, 403)
        self.now = effective_at
        deadline = monotonic() + 8
        while monotonic() < deadline:
            response = owner.client.get(url)
            self.assertEqual(response.status_code, 200, response.text)
            data = response.json()["data"]
            if data["status"] != "queued":
                self.assertEqual((data["status"], data["failureCode"]), ("failed", "AUTHORITY_CHANGED"))
                break
            sleep(0.08)
        else:
            self.fail("撤权后未收到实际撤回失败回执")
        versions = owner.client.get(f"/api/v1/children/{owner.child.child_id}/plans")
        self.assertEqual(versions.status_code, 200, versions.text)
        self.assertEqual(versions.json()["data"][0]["status"], "published")
