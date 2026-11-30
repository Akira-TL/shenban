from datetime import timedelta
from uuid import uuid4

from shenban.product.consents.issuance.service import issue_synthetic_consent_permission

from .support import ProductTestCase


class ConsentPagingTests(ProductTestCase):
    def test_cursor_and_limit_reject_mixed_scopes_and_recheck_access(self) -> None:
        fixture = self.registered_child(model_improvement=True)
        path = f"/api/v1/children/{fixture.child.child_id}/consents"
        first = fixture.client.get(path, params={"limit": 1, "includeHistory": "true"})
        self.assertEqual(first.status_code, 200)
        self.assertEqual(len(first.json()["data"]), 1)
        cursor = first.json()["meta"]["nextCursor"]
        self.assertTrue(first.json()["meta"]["hasMore"])
        self.assertEqual(fixture.client.get(path, params={"cursor": cursor}).status_code, 422)
        other = self.registered_child()
        other_path = f"/api/v1/children/{other.child.child_id}/consents"
        self.assertEqual(
            other.client.get(other_path, params={"cursor": cursor, "includeHistory": "true"}).status_code, 422
        )
        self.assertEqual(
            fixture.client.get(other_path, params={"cursor": cursor, "includeHistory": "true"}).status_code, 422
        )
        self.assertEqual(other.client.get(path).status_code, 404)
        for value in ("", "bad%cursor", "x" * 2049):
            with self.subTest(cursor=value[:10]):
                result = fixture.client.get(path, params={"cursor": value})
                self.assertEqual(result.status_code, 422)
                self.assertEqual(result.json()["error"]["fieldErrors"][0]["field"], "cursor")
        for limit in (0, 101, -1, "invalid", "1.5"):
            with self.subTest(limit=limit):
                self.assertEqual(fixture.client.get(path, params={"limit": limit}).status_code, 422)
        maximum = fixture.client.get(path, params={"limit": 100, "includeHistory": "true"})
        self.assertEqual(maximum.status_code, 200)
        self.assertEqual(len(maximum.json()["data"]), 2)
        archived = fixture.client.post(
            f"/api/v1/children/{fixture.child.child_id}/archive",
            json={"reason": "归档后不可继续活动清单", "expectedRevision": 1},
            headers=fixture.headers(),
        )
        self.assertEqual(archived.status_code, 200)
        self.assertEqual(fixture.client.get(path, params={"cursor": cursor, "includeHistory": "true"}).status_code, 404)

    def test_newer_renewal_requires_refresh_and_does_not_shift_existing_history_pages(self) -> None:
        fixture = self.registered_child(model_improvement=True)
        path = f"/api/v1/children/{fixture.child.child_id}/consents"
        first = fixture.client.get(path, params={"limit": 1, "includeHistory": "true"}).json()
        self.now += timedelta(seconds=1)
        permit = issue_synthetic_consent_permission(
            self.settings, fixture.actor_id, fixture.child.child_id, "model_improvement", clock=lambda: self.now
        )
        created = fixture.client.post(
            path,
            json={
                "purpose": "model_improvement",
                "policyVersion": permit.policy_version,
                "evidenceRef": permit.evidence_ref,
            },
            headers=fixture.headers(),
        )
        self.assertEqual(created.status_code, 201)
        new_id = created.json()["data"]["consentId"]
        rest = fixture.client.get(path, params={"cursor": first["meta"]["nextCursor"], "includeHistory": "true"}).json()
        self.assertEqual(len(rest["data"]), 1)
        self.assertNotEqual(rest["data"][0]["consentId"], first["data"][0]["consentId"])
        self.assertNotEqual(rest["data"][0]["consentId"], new_id)
        refreshed = fixture.client.get(path, params={"includeHistory": "true"}).json()["data"]
        self.assertEqual(len(refreshed), 3)
        self.assertEqual(refreshed[0]["consentId"], new_id)
        withdrawn = fixture.client.post(
            f"/api/v1/consents/{new_id}/revoke",
            json={"reason": "验证历史保留", "expectedRevision": 1},
            headers=fixture.headers(),
        )
        self.assertEqual(withdrawn.status_code, 200)
        current = fixture.client.get(path).json()["data"]
        self.assertEqual(len(current), 2)
        self.assertEqual(next(item for item in current if item["purpose"] == "model_improvement")["consentId"], new_id)
        history = fixture.client.get(path, params={"includeHistory": "true"}).json()["data"]
        self.assertEqual(len(history), 3)
        self.assertIsNotNone(history[0]["revokedAt"])

    def test_history_uses_bounded_pages_without_losing_equal_time_records(self) -> None:
        fixture = self.registered_child()
        path = f"/api/v1/children/{fixture.child.child_id}/consents"
        created_ids = {fixture.client.get(path).json()["data"][0]["consentId"]}
        for _ in range(25):
            permit = issue_synthetic_consent_permission(
                self.settings, fixture.actor_id, fixture.child.child_id, "model_improvement", clock=lambda: self.now
            )
            result = fixture.client.post(
                path,
                json={
                    "purpose": "model_improvement",
                    "policyVersion": permit.policy_version,
                    "evidenceRef": permit.evidence_ref,
                },
                headers=fixture.headers(str(uuid4())),
            )
            self.assertEqual(result.status_code, 201)
            created_ids.add(result.json()["data"]["consentId"])
        first = fixture.client.get(path, params={"includeHistory": "true"})
        self.assertEqual(first.status_code, 200)
        self.assertEqual(len(first.json()["data"]), 20)
        self.assertTrue(first.json()["meta"]["hasMore"])
        cursor = first.json()["meta"]["nextCursor"]
        self.assertIsInstance(cursor, str)
        second = fixture.client.get(path, params={"includeHistory": "true", "cursor": cursor})
        self.assertEqual(second.status_code, 200)
        self.assertEqual(len(second.json()["data"]), 6)
        self.assertFalse(second.json()["meta"]["hasMore"])
        self.assertIsNone(second.json()["meta"]["nextCursor"])
        actual_ids = [item["consentId"] for item in first.json()["data"] + second.json()["data"]]
        self.assertEqual(set(actual_ids), created_ids)
        self.assertEqual(actual_ids, sorted(created_ids, reverse=True))
        current = fixture.client.get(path).json()
        self.assertEqual(len(current["data"]), 2)
        self.assertFalse(current["meta"]["hasMore"])
