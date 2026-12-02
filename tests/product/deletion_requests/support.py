from datetime import datetime
from time import monotonic, sleep
from unittest import TestCase
from uuid import UUID

from shenban.product.database import ProductSettings
from shenban.product.deletion_requests.models import DeletionJob, DeletionReceipt
from shenban.product.identity import issue_credential
from shenban.product.responses import ApiReply
from tests.product.support import ChildFixture

REQUESTS = "/api/v1/deletion-requests"


def submit_recordings(test: TestCase, owner: ChildFixture, settings: ProductSettings, now: datetime) -> DeletionJob:
    scope = {"childId": owner.child.child_id, "resourceTypes": ["recordings"]}
    credential = issue_credential(settings, owner.actor_id, clock=lambda: now).credential
    verified = owner.client.post(
        f"{REQUESTS}/verification", json={**scope, "credential": credential}, headers=owner.headers()
    )
    test.assertEqual(verified.status_code, 201, verified.text)
    reply = owner.client.post(
        REQUESTS,
        json={**scope, "reason": "隔离原音处置测试", "guardianProofRef": verified.json()["data"]["guardianProofRef"]},
        headers=owner.headers(),
    )
    test.assertEqual(reply.status_code, 202, reply.text)
    return ApiReply[DeletionReceipt].model_validate_json(reply.content).data.job


def wait_for_deletion(test: TestCase, owner: ChildFixture, job: UUID) -> DeletionJob:
    deadline = monotonic() + 8
    while monotonic() < deadline:
        reply = owner.client.get(f"{REQUESTS}/{job}")
        test.assertEqual(reply.status_code, 200, reply.text)
        current = ApiReply[DeletionReceipt].model_validate_json(reply.content).data.job
        if current.status != "queued":
            return current
        sleep(0.05)
    test.fail("原音删除未返回实际处置结果")
