import shutil
from datetime import timedelta
from importlib.util import find_spec
from pathlib import Path
from subprocess import run

from shenban.product.database import connect
from tests.product.report_exports.support import ReportExportCase

EXPORTS = "/api/v1/exports"


class ReportExportLifecycleTests(ReportExportCase):
    def test_json_uses_selected_signed_version_and_expires(self) -> None:
        original = "签发版本原有的专业观察"
        version_id = self.signed_version(original)
        self.allow_exports(5)
        scope = f"/api/v1/report-versions/{version_id}/export-options"
        options = self.family.client.get(scope)
        self.assertEqual(options.status_code, 200, options.text)
        self.assertEqual(options.json()["data"]["formats"], ["json"])
        key = self.family.headers()
        body = {
            "resourceType": "report_versions",
            "childId": self.family.child.child_id,
            "filters": {"reportVersionId": version_id},
            "format": "json",
            "purpose": "确认签发版并归档",
        }
        first = self.family.client.post(EXPORTS, json=body, headers=key)
        self.assertEqual(first.status_code, 202, first.text)
        request = first.json()["data"]
        self.assertEqual(request["status"], "queued")
        self.assertEqual(request["filterSnapshot"], {"reportVersionId": version_id})
        retry = self.family.client.post(EXPORTS, json=body, headers=key)
        self.assertEqual(retry.status_code, 202, retry.text)
        self.assertEqual(retry.json()["data"], request)
        changed_key = self.family.client.post(EXPORTS, json={**body, "purpose": "不同用途"}, headers=key)
        self.assertEqual(changed_key.status_code, 409, changed_key.text)
        cross_type = self.family.client.post(
            EXPORTS, json={**body, "resourceType": "expression_records", "filters": {}}, headers=key
        )
        self.assertEqual(cross_type.status_code, 409, cross_type.text)
        unapproved_pdf = self.family.client.post(EXPORTS, json={**body, "format": "pdf"}, headers=self.family.headers())
        self.assertEqual(unapproved_pdf.status_code, 503, unapproved_pdf.text)

        later = self.staff.client.patch(
            f"/api/v1/reports/{self.report_id}/draft",
            json={"conclusion": "更正后新建的草稿", "expectedRevision": 5},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(later.status_code, 200, later.text)
        self.assertEqual(self.process_one(), request["exportId"])
        endpoint = f"{EXPORTS}/{request['exportId']}"
        self.assertEqual(self.family.client.get(endpoint).json()["data"]["status"], "completed")
        artifact = self.family.client.get(f"{endpoint}/download")
        self.assertEqual(artifact.status_code, 200, artifact.text)
        self.assertEqual(artifact.headers["cache-control"], "no-store")
        self.assertEqual(artifact.headers["content-type"], "application/json")
        payload = artifact.json()["report"]
        self.assertEqual(payload["conclusion"], original)
        self.assertEqual(payload["reportVersionId"], version_id)
        self.assertEqual(payload["scoreSource"]["numerator"], 3)
        self.assertNotIn("actions", payload)
        self.assertNotIn("notificationEventId", payload)

        self.now += timedelta(seconds=6)
        self.assertEqual(self.family.client.get(f"{endpoint}/download").status_code, 410)
        with connect(self.settings) as conn:
            row = conn.execute(
                "SELECT status,file_ref,payload FROM product_report_exports WHERE export_id=?", (request["exportId"],)
            ).fetchone()
        self.assertEqual(row, ("expired", None, None))
        self.now += timedelta(hours=1)
        status = self.family.client.get(endpoint)
        self.assertEqual(status.status_code, 200, status.text)
        self.assertEqual(status.json()["data"]["status"], "expired")
        expired = self.family.client.get(f"{endpoint}/download")
        self.assertEqual(expired.status_code, 410, expired.text)
        self.assertEqual(expired.json()["error"]["code"], "RESOURCE_EXPIRED")

    def test_approved_pdf_is_a_downloadable_pdf_with_version_data(self) -> None:
        font = Path("/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf")
        if not font.is_file() or find_spec("matplotlib") is None or shutil.which("pdftotext") is None:
            self.skipTest("本机需要已配置的中文字体、PDF 渲染和文本提取")
        version_id = self.signed_version("导出签发报告的中文结论")
        self.allow_exports(600, font=font)
        options = self.family.client.get(f"/api/v1/report-versions/{version_id}/export-options")
        self.assertEqual(options.json()["data"]["formats"], ["json", "pdf"])
        reply = self.family.client.post(
            EXPORTS,
            headers=self.family.headers(),
            json={
                "resourceType": "report_versions",
                "childId": self.family.child.child_id,
                "filters": {"reportVersionId": version_id},
                "format": "pdf",
                "purpose": "保存签发报告",
            },
        )
        self.assertEqual(reply.status_code, 202, reply.text)
        export_id = reply.json()["data"]["exportId"]
        self.assertEqual(self.process_one(), export_id)
        artifact = self.family.client.get(f"{EXPORTS}/{export_id}/download")
        self.assertEqual(artifact.status_code, 200, artifact.text)
        self.assertEqual(artifact.headers["content-type"], "application/pdf")
        self.assertTrue(artifact.content.startswith(b"%PDF-"))
        extracted = run(
            ["pdftotext", "-", "-"], input=artifact.content, capture_output=True, check=True
        ).stdout.decode()
        self.assertIn("导出签发报告的中文结论", extracted.replace(" ", "").replace("\n", ""))
        self.assertIn(version_id, extracted.replace("\n", ""))
