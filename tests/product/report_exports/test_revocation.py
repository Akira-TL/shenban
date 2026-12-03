from shenban.product.database import connect
from tests.product.report_exports.support import ReportExportCase

EXPORTS = "/api/v1/exports"


class ReportExportRevocationTests(ReportExportCase):
    def test_org_grant_revocation_clears_existing_file_and_pending_job(self) -> None:
        version_id = self.signed_version("用于授权撤回的签发报告")
        self.allow_exports(600)
        body = {
            "resourceType": "report_versions",
            "childId": self.family.child.child_id,
            "filters": {"reportVersionId": version_id},
            "format": "json",
            "purpose": "授权内版本归档",
        }
        ready = self.staff.client.post(EXPORTS, json=body, headers=self.staff.headers(self.org_id))
        self.assertEqual(ready.status_code, 202, ready.text)
        ready_id = ready.json()["data"]["exportId"]
        self.assertEqual(self.process_one(), ready_id)
        queued = self.staff.client.post(EXPORTS, json=body, headers=self.staff.headers(self.org_id))
        self.assertEqual(queued.status_code, 202, queued.text)
        queued_id = queued.json()["data"]["exportId"]

        self.save_grant(
            self.family, self.org_id, self.grant.model_copy(update={"status": "revoked", "expected_revision": 2})
        )
        for export_id in (ready_id, queued_id):
            response = self.staff.client.get(f"{EXPORTS}/{export_id}/download", headers=self.org_headers)
            self.assertEqual(response.status_code, 403, response.text)
        with connect(self.settings) as conn:
            states = conn.execute(
                "SELECT status,file_ref,payload FROM product_report_exports WHERE export_id IN (?,?)",
                (ready_id, queued_id),
            ).fetchall()
        self.assertEqual(states, [("failed", None, None), ("failed", None, None)])
        self.assertIsNone(self.process_one())

        configured = self.configure_grant(self.family, self.staff_actions)
        self.save_grant(self.family, self.org_id, configured.model_copy(update={"expected_revision": 3}))
        self.save_grant(self.family, self.org_id, self.grant.model_copy(update={"expected_revision": 4}))
        denied = self.staff.client.get(f"{EXPORTS}/{ready_id}/download", headers=self.org_headers)
        self.assertEqual(denied.status_code, 403, denied.text)
        replacement = self.staff.client.post(EXPORTS, json=body, headers=self.staff.headers(self.org_id))
        self.assertEqual(replacement.status_code, 202, replacement.text)
        self.assertNotEqual(replacement.json()["data"]["exportId"], ready_id)

    def test_guardian_service_revocation_clears_the_attachment(self) -> None:
        version_id = self.signed_version("用于家庭服务同意撤回的签发报告")
        self.allow_exports(600)
        ready = self.family.client.post(
            EXPORTS,
            json={
                "resourceType": "report_versions",
                "childId": self.family.child.child_id,
                "filters": {"reportVersionId": version_id},
                "format": "json",
                "purpose": "报告归档",
            },
            headers=self.family.headers(),
        )
        self.assertEqual(ready.status_code, 202, ready.text)
        export_id = ready.json()["data"]["exportId"]
        self.assertEqual(self.process_one(), export_id)

        revoked = self.family.client.post(
            f"/api/v1/consents/{self.grant.consent_id}/revoke",
            json={"reason": "停止原服务对这份资料的使用", "expectedRevision": 1},
            headers=self.family.headers(),
        )
        self.assertEqual(revoked.status_code, 200, revoked.text)
        self.assertIsNotNone(revoked.json()["data"]["revokedAt"])
        denied = self.family.client.get(f"{EXPORTS}/{export_id}/download")
        self.assertEqual(denied.status_code, 403, denied.text)
        with connect(self.settings) as conn:
            state = conn.execute(
                "SELECT status,error_code,file_ref,payload FROM product_report_exports WHERE export_id=?", (export_id,)
            ).fetchone()
        self.assertEqual(state, ("failed", "CONSENT_REVOKED", None, None))
