from uuid import uuid4

from tests.product.support import ProductTestCase


class ReportVisibilityTests(ProductTestCase):
    def test_guardian_cannot_submit_or_approve_review(self) -> None:
        guardian = self.registered_child()
        path = f"/api/v1/reports/{uuid4()}"
        current = {"version": 1, "expectedRevision": 1}
        for action in ("submit", "approve"):
            with self.subTest(action=action):
                response = guardian.client.post(
                    f"{path}/review", json={**current, "action": action}, headers=guardian.headers()
                )
                self.assertEqual(response.status_code, 403, response.text)
                self.assertEqual(response.json()["error"]["code"], "GRANT_DENIED", response.text)
