from tests.product.reports.support import ReportCase
from tests.product.reports.test_review import install_qualifications


class ReportExportRequestTests(ReportCase):
    def test_signed_report_requires_approved_export_retention(self) -> None:
        root = f"/api/v1/reports/{self.report_id}"
        install_qualifications(self)
        content = self.staff.client.patch(
            f"{root}/draft",
            json={"conclusion": "验证已有签发版本的导出门禁", "expectedRevision": 1},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(content.status_code, 200, content.text)
        for actor, action, revision in ((self.staff, "submit", 2), (self.reviewer, "approve", 3)):
            review = actor.client.post(
                f"{root}/review",
                json={"version": 1, "expectedRevision": revision, "action": action},
                headers=actor.headers(self.org_id),
            )
            self.assertEqual(review.status_code, 200, review.text)
        signed = self.signer.client.post(
            f"{root}/sign",
            json={"version": 1, "expectedRevision": 4, "snapshotHash": review.json()["data"]["snapshotHash"]},
            headers=self.signer.headers(self.org_id),
        )
        self.assertEqual(signed.status_code, 200, signed.text)
        version = signed.json()["data"]["reportVersionId"]
        request = self.family.client.post(
            "/api/v1/exports",
            headers=self.family.headers(),
            json={
                "resourceType": "report_versions",
                "childId": self.family.child.child_id,
                "filters": {"reportVersionId": version},
                "format": "json",
                "purpose": "家庭康复记录归档",
            },
        )
        self.assertEqual(request.status_code, 503, request.text)
        self.assertEqual(request.json()["error"]["code"], "EXPORT_POLICY_UNAVAILABLE")
