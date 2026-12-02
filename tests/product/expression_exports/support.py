from datetime import datetime
from time import monotonic, sleep
from typing import NotRequired, TypedDict
from uuid import UUID

from fastapi.testclient import TestClient
from httpx import Response

from shenban.product.consents.issuance.models import CreateConsent
from shenban.product.consents.issuance.service import issue_synthetic_consent_permission
from tests.product.expression_sessions.support import ExpressionCase
from tests.product.support import ChildFixture

EXPORTS = "/api/v1/exports"


class FilterBody(TypedDict):
    category: NotRequired[str]
    q: NotRequired[str]
    start: NotRequired[str]
    end: NotRequired[str]


class ExportBody(TypedDict):
    childId: str
    resourceType: str
    filters: FilterBody
    format: str
    purpose: str


class ExportCase(ExpressionCase):
    def body(self, owner: ChildFixture) -> ExportBody:
        return {
            "childId": owner.child.child_id,
            "resourceType": "expression_records",
            "filters": {},
            "format": "json",
            "purpose": "家庭记录核对",
        }

    def submit(self, client: TestClient, owner: ChildFixture, body: ExportBody | None = None) -> str:
        response = client.post(EXPORTS, json=body or self.body(owner), headers=owner.headers())
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json()["data"]["status"], "queued")
        self.assertIsNone(response.json()["data"]["fileRef"])
        return str(UUID(response.json()["data"]["exportId"]))

    def terminal(self, client: TestClient, identifier: str) -> Response:
        deadline = monotonic() + 5
        while True:
            response: Response = client.get(f"{EXPORTS}/{identifier}")
            self.assertEqual(response.status_code, 200, response.text)
            if response.json()["data"]["status"] not in ("queued", "running"):
                return response
            if monotonic() >= deadline:
                self.fail(f"导出未到达终态：{response.text}")
            sleep(0.01)

    def save_expression(self, actor: ChildFixture, text: str) -> str:
        expression = self.created(actor, {"source": "text", "sceneId": str(self.daily(actor).scene_id), "text": text})
        response = actor.client.post(
            f"/api/v1/expression-sessions/{expression.session_id}/confirm",
            json={"confirmedText": text, "expectedRevision": 1},
            headers=actor.headers(),
        )
        self.assertEqual(response.status_code, 200, response.text)
        return str(response.json()["data"]["recordId"])

    def issue_service(self, owner: ChildFixture, expires_at: datetime | None = None) -> str:
        permission = issue_synthetic_consent_permission(
            self.settings,
            owner.actor_id,
            owner.child.child_id,
            "service",
            expires_at=expires_at,
            clock=lambda: self.now,
        )
        body = CreateConsent(
            purpose="service",
            policy_version=permission.policy_version,
            evidence_ref=permission.evidence_ref,
            expires_at=permission.consent_expires_at,
        )
        response = owner.client.post(
            f"/api/v1/children/{owner.child.child_id}/consents",
            json=body.model_dump(mode="json", by_alias=True),
            headers=owner.headers(),
        )
        self.assertEqual(response.status_code, 201, response.text)
        return str(response.json()["data"]["consentId"])
