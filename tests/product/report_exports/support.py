import json
from contextlib import nullcontext
from dataclasses import replace
from datetime import timedelta
from functools import cached_property
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI

from shenban.product.access import ProductAccess
from shenban.product.report_exports.service import ReportExports
from shenban.product.report_exports.worker import claim, process
from shenban.product.reports.service import Reports
from tests.product.reports.support import ReportCase
from tests.product.reports.test_review import install_qualifications


class ReportExportCase(ReportCase):
    @cached_property
    def application(self) -> FastAPI:
        self.export_policy_path = self.root / "report-export-policies.json"
        self.settings = replace(self.settings, report_export_policies_path=self.export_policy_path)
        app = super().application
        app.router.lifespan_context = lambda _: nullcontext()
        return app

    def allow_exports(self, ttl_seconds: int, *, font: Path | None = None) -> None:
        pdf = None
        if font is not None:
            pdf = {"layoutId": "rehabilitation-support-v1", "layoutApprovalRef": str(uuid4()), "fontPath": str(font)}
        policy = {
            "approvals": [
                {
                    "orgId": self.org_id,
                    "policyRef": str(uuid4()),
                    "policyRevision": 1,
                    "validFrom": (self.now - timedelta(minutes=1)).isoformat(),
                    "expiresAt": (self.now + timedelta(hours=1)).isoformat(),
                    "purpose": "rehabilitation_support_record",
                    "ttlSeconds": ttl_seconds,
                    "pdf": pdf,
                }
            ],
        }
        self.export_policy_path.write_text(json.dumps(policy))
        self.export_policy_path.chmod(0o600)

    def signed_version(self, conclusion: str) -> str:
        root = f"/api/v1/reports/{self.report_id}"
        install_qualifications(self)
        saved = self.staff.client.patch(
            f"{root}/draft",
            json={"conclusion": conclusion, "expectedRevision": 1},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        submitted = self.staff.client.post(
            f"{root}/review",
            json={"version": 1, "expectedRevision": 2, "action": "submit"},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(submitted.status_code, 200, submitted.text)
        approved = self.reviewer.client.post(
            f"{root}/review",
            json={"version": 1, "expectedRevision": 3, "action": "approve"},
            headers=self.reviewer.headers(self.org_id),
        )
        self.assertEqual(approved.status_code, 200, approved.text)
        result = self.signer.client.post(
            f"{root}/sign",
            json={"version": 1, "expectedRevision": 4, "snapshotHash": approved.json()["data"]["snapshotHash"]},
            headers=self.signer.headers(self.org_id),
        )
        self.assertEqual(result.status_code, 200, result.text)
        return str(result.json()["data"]["reportVersionId"])

    def process_one(self) -> str | None:
        exports = ReportExports(Reports(ProductAccess(self.settings, lambda: self.now)))
        job = claim(exports)
        if job is None:
            return None
        process(exports, job)
        return str(job.view.export_id)
