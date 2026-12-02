import json
from uuid import uuid4

from shenban.product.database import connect
from shenban.product.identity.models import IdentityResponse
from tests.product.child_workspace.support import WorkspaceCase

from .support import EXPORTS, ExportCase


class RequestTests(ExportCase):
    def test_replay_returns_same_job_with_normalized_input_and_conflicts_on_changed_body(self) -> None:
        owner = self.registered_child()
        client = owner.client
        key = str(uuid4())
        body = self.body(owner)
        body["purpose"] = "  Cafe\u0301  "
        body["filters"] = {"q": "  温水  "}
        first = client.post(EXPORTS, json=body, headers=owner.headers(key))
        self.assertEqual(first.status_code, 202, first.text)
        data = first.json()["data"]
        self.assertEqual(data["purpose"], "Café")
        self.assertEqual(data["filterSnapshot"], {"q": "温水"})
        self.assertEqual(first.json()["meta"]["operationId"], key)
        identifier = data["exportId"]
        self.assertEqual(self.terminal(client, identifier).json()["data"]["status"], "completed")

        body["purpose"] = "Café"
        body["filters"] = {"q": "温水"}
        again = client.post(EXPORTS, json=body, headers=owner.headers(key))
        self.assertEqual(again.status_code, 202, again.text)
        self.assertEqual(again.json()["data"]["exportId"], identifier)
        self.assertEqual(again.json()["data"]["expiresAt"], data["expiresAt"])
        body["purpose"] = "另一个用途"
        changed = client.post(EXPORTS, json=body, headers=owner.headers(key))
        self.assertEqual(changed.status_code, 409, changed.text)
        self.assertEqual(changed.json()["error"]["code"], "IDEMPOTENCY_MISMATCH")

        opened = client.get(f"{EXPORTS}/{identifier}/download")
        self.assertEqual(opened.status_code, 200, opened.text)
        with connect(self.settings) as connection:
            events = connection.execute(
                "SELECT action,diff,purpose,result,request_id FROM product_audit_events WHERE resource_id=?",
                (identifier,),
            ).fetchall()
        self.assertCountEqual(
            [event[0] for event in events],
            [
                "expression_export.requested",
                "expression_export.running",
                "expression_export.completed",
                "expression_export.downloaded",
            ],
        )
        for _, diff, purpose, status, _ in events:
            self.assertEqual(set(json.loads(diff)), {"fields", "revision"})
            self.assertNotIn("温水", diff)
            self.assertNotIn("Café", diff)
            self.assertIsNone(purpose)
            self.assertIn(status, ("queued", "running", "completed"))
        download = next(event for event in events if event[0] == "expression_export.downloaded")
        self.assertEqual(download[4], opened.headers["X-Request-ID"])

    def test_uuid_write_token_resource_format_and_filter_are_validated(self) -> None:
        owner = self.registered_child()
        client = owner.client
        body = self.body(owner)
        denied = client.post(EXPORTS, json=body, headers={"Idempotency-Key": str(uuid4())})
        self.assertEqual(denied.status_code, 403, denied.text)
        bad_key = client.post(EXPORTS, json=body, headers=owner.headers("not-a-uuid"))
        self.assertEqual(bad_key.status_code, 422, bad_key.text)
        for invalid in (
            {**body, "resourceType": "reports"},
            {**body, "format": "pdf"},
            {**body, "filters": {"childId": owner.child.child_id}},
            {**body, "filters": {"start": "2026-12-03", "end": "2026-12-01"}},
        ):
            with self.subTest(filters=invalid):
                response = client.post(EXPORTS, json=invalid, headers=owner.headers())
                self.assertEqual(response.status_code, 422, response.text)

    def test_empty_or_overlong_purpose_is_rejected(self) -> None:
        owner = self.registered_child()
        client = owner.client
        body = self.body(owner)
        for value in ("", " \t\u3000\n ", "核" * 201):
            with self.subTest(purpose=value):
                body["purpose"] = value
                response = client.post(EXPORTS, json=body, headers=owner.headers())
                self.assertEqual(response.status_code, 422, response.text)


class ScopeTests(WorkspaceCase, ExportCase):
    def test_rejects_other_family_and_child_session_at_the_endpoints(self) -> None:
        owner, outsider = self.registered_child(), self.registered_child()
        client = owner.client
        identifier = self.submit(client, owner)
        self.assertEqual(self.terminal(client, identifier).json()["data"]["status"], "completed")
        other = outsider.client
        cross_family = other.post(EXPORTS, json=self.body(owner), headers=outsider.headers())
        self.assertIn(cross_family.status_code, (403, 404))
        self.assertEqual(other.get(f"{EXPORTS}/{identifier}").status_code, 404)
        self.assertEqual(other.get(f"{EXPORTS}/{identifier}/download").status_code, 404)

        device, adult = self.other_device(owner.actor_id)
        switched = self.activate(device, owner.child.child_id, adult.meta.csrf_token)
        self.assertEqual(switched.status_code, 200, switched.text)
        child = IdentityResponse.model_validate_json(device.get("/api/v1/me").content)
        child_client = device
        headers = {"X-CSRF-Token": child.meta.csrf_token, "Idempotency-Key": str(uuid4())}
        denied = child_client.post(EXPORTS, json=self.body(owner), headers=headers)
        self.assertIn(denied.status_code, (403, 404))
        self.assertEqual(child_client.get(f"{EXPORTS}/{identifier}/download").status_code, 404)
