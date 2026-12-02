import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from time import monotonic, sleep
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.expression_exports.policy import retention_deadline
from shenban.product.identity.models import IdentityResponse
from tests.product.child_workspace.support import WorkspaceCase

from .support import EXPORTS, ExportCase

TTL_SETTING = "SHENBAN_EXPRESSION_EXPORT_TEST_TTL_SECONDS"


@asynccontextmanager
async def without_workers(_: FastAPI) -> AsyncIterator[None]:
    yield


class PendingExportTests(WorkspaceCase, ExportCase):
    def client(self) -> TestClient:
        client = super().client()
        assert isinstance(client.app, FastAPI)
        client.app.router.lifespan_context = without_workers
        return client

    def restart(self, browser: TestClient) -> TestClient:
        client = self.enterContext(super().client())
        client.cookies.update(browser.cookies)
        return client

    def test_queued_export_survives_restart_and_is_unavailable_before_generation(self) -> None:
        owner = self.registered_child()
        record = self.save_expression(owner, "稍后准备下载。")
        stopped = owner.client
        identifier = self.submit(stopped, owner)
        path = f"{EXPORTS}/{identifier}"
        self.assertEqual(stopped.get(path).json()["data"]["status"], "queued")
        self.assertEqual(stopped.get(f"{path}/download").status_code, 409)

        active = self.restart(owner.client)
        self.assertEqual(self.terminal(active, identifier).json()["data"]["status"], "completed")
        download = active.get(f"{path}/download")
        self.assertEqual(download.status_code, 200, download.text)
        self.assertEqual([item["recordId"] for item in download.json()["records"]], [record])

    def test_worker_refuses_a_revoked_original_session_after_new_login(self) -> None:
        owner = self.registered_child()
        stopped = owner.client
        identifier = self.submit(stopped, owner)
        session = IdentityResponse.model_validate_json(owner.client.get("/api/v1/me").content)
        logout = owner.client.post(
            "/api/v1/session/logout", json={"sessionId": session.meta.session_id}, headers=owner.headers()
        )
        self.assertEqual(logout.status_code, 204, logout.text)

        fresh, _ = self.other_device(owner.actor_id)
        active = self.restart(fresh)
        failed = self.terminal(active, identifier).json()["data"]
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["errorCode"], "SESSION_EXPIRED")
        self.assertIsNone(failed["fileRef"])
        download = active.get(f"{EXPORTS}/{identifier}/download")
        self.assertEqual(download.status_code, 409, download.text)

    def test_worker_refuses_persisted_formal_scope_before_running(self) -> None:
        owner = self.registered_child()
        identifier = self.submit(owner.client, owner)
        with connect(self.settings) as connection:
            connection.execute(
                "UPDATE product_expression_exports SET binding_json=json_set(binding_json,'$.data_origin','real') "
                "WHERE export_id=?",
                (identifier,),
            )
        active = self.restart(owner.client)
        path = f"{EXPORTS}/{identifier}"
        for endpoint in (path, f"{path}/download"):
            denied = active.get(endpoint)
            self.assertEqual(denied.status_code, 503, denied.text)
            self.assertEqual(denied.json()["error"]["code"], "EXPORT_POLICY_UNAVAILABLE")
        until = monotonic() + 5
        while True:
            with connect(self.settings) as connection:
                stored = connection.execute(
                    "SELECT status,error_code,file_ref,payload FROM product_expression_exports WHERE export_id=?",
                    (identifier,),
                ).fetchone()
            if stored[0] == "failed" or monotonic() >= until:
                break
            sleep(0.01)
        self.assertEqual(stored, ("failed", "EXPORT_POLICY_UNAVAILABLE", None, None))
        with connect(self.settings) as connection:
            actions = connection.execute(
                "SELECT action FROM product_audit_events WHERE resource_id=?", (identifier,)
            ).fetchall()
        self.assertCountEqual(actions, [("expression_export.requested",), ("expression_export.failed",)])


class LifecycleTests(ExportCase):
    def test_revoking_and_reissuing_service_does_not_reopen_original_file_or_replay(self) -> None:
        owner = self.registered_child()
        self.save_expression(owner, "请帮我找一下。")
        client = owner.client
        key = str(uuid4())
        body = self.body(owner)
        response = client.post(EXPORTS, json=body, headers=owner.headers(key))
        self.assertEqual(response.status_code, 202, response.text)
        identifier = response.json()["data"]["exportId"]
        path = f"{EXPORTS}/{identifier}"
        self.assertEqual(self.terminal(client, identifier).json()["data"]["status"], "completed")
        self.assertEqual(client.get(f"{path}/download").status_code, 200)

        revoked = self.revoke_service(owner)
        self.assertEqual(revoked.status_code, 200, revoked.text)
        for endpoint in (path, f"{path}/download"):
            refused = client.get(endpoint)
            self.assertEqual(refused.status_code, 403, refused.text)

        self.issue_service(owner)
        for endpoint in (path, f"{path}/download"):
            refused = client.get(endpoint)
            self.assertEqual(refused.status_code, 403, refused.text)
        denied_replay = client.post(EXPORTS, json=body, headers=owner.headers(key))
        self.assertEqual(denied_replay.status_code, 403, denied_replay.text)
        new_record = self.save_expression(owner, "我现在想休息。")
        renewed = self.submit(client, owner)
        self.assertEqual(self.terminal(client, renewed).json()["data"]["status"], "completed")
        download = client.get(f"{EXPORTS}/{renewed}/download")
        self.assertEqual(download.status_code, 200, download.text)
        self.assertEqual([item["recordId"] for item in download.json()["records"]], [new_record])

    def test_expiry_cannot_outlast_known_consent(self) -> None:
        self.enterContext(patch.dict(os.environ, {TTL_SETTING: "600"}))
        owner = self.registered_child()
        revoked = self.revoke_service(owner)
        self.assertEqual(revoked.status_code, 200, revoked.text)
        cutoff = self.now + timedelta(minutes=2)
        self.issue_service(owner, cutoff)
        client = owner.client
        identifier = self.submit(client, owner)
        completed = self.terminal(client, identifier).json()["data"]
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(datetime.fromisoformat(completed["expiresAt"]), cutoff)
        self.now = cutoff
        result = client.get(f"{EXPORTS}/{identifier}/download")
        self.assertEqual(result.status_code, 403, result.text)

    def test_technical_expiry_fences_completed_attachment_at_deadline(self) -> None:
        self.settings = replace(self.settings, session_ttl_seconds=172800)
        owner = self.registered_child()
        client = owner.client
        identifier = self.submit(client, owner)
        completed = self.terminal(client, identifier).json()["data"]
        self.assertEqual(completed["status"], "completed")
        cutoff = self.now + timedelta(hours=24)
        self.assertEqual(datetime.fromisoformat(completed["expiresAt"]), cutoff)
        path = f"{EXPORTS}/{identifier}"
        self.now = cutoff
        download = client.get(f"{path}/download")
        self.assertEqual(download.status_code, 410, download.text)
        status = client.get(path)
        self.assertEqual(status.status_code, 200, status.text)
        self.assertEqual(status.json()["data"]["status"], "expired")
        self.assertIsNone(status.json()["data"]["fileRef"])

    def test_short_local_lifetime_also_limits_existing_attachment(self) -> None:
        self.enterContext(patch.dict(os.environ, {TTL_SETTING: "180"}))
        owner = self.registered_child()
        client = owner.client
        identifier = self.submit(client, owner)
        completed = self.terminal(client, identifier).json()["data"]
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(datetime.fromisoformat(completed["expiresAt"]), self.now + timedelta(seconds=180))
        path = f"{EXPORTS}/{identifier}/download"
        self.assertEqual(client.get(path).status_code, 200)
        self.now += timedelta(seconds=60)
        with patch.dict(os.environ, {TTL_SETTING: "60"}):
            expired = client.get(path)
            self.assertEqual(expired.status_code, 410, expired.text)
        self.assertEqual(client.get(path).status_code, 410)

    def test_configuration_cannot_extend_the_synthetic_limit_or_enable_formal_data(self) -> None:
        owner = self.registered_child()
        with patch.dict(os.environ, {TTL_SETTING: "86401"}):
            rejected = owner.client.post(EXPORTS, json=self.body(owner), headers=owner.headers())
            self.assertEqual(rejected.status_code, 503, rejected.text)
            self.assertEqual(rejected.json()["error"]["code"], "EXPORT_POLICY_UNAVAILABLE")
        with patch.dict(os.environ, {TTL_SETTING: "60"}), self.assertRaises(ProductError) as rejected_formal:
            retention_deadline("real", self.now)
        self.assertEqual(rejected_formal.exception.code, "EXPORT_POLICY_UNAVAILABLE")
