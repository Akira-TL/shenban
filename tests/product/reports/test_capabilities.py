from unittest.mock import patch

from shenban.product.assessment_scales.models import CapabilityRule, ScaleAggregation, ScaleSnapshot
from shenban.product.reports.models import ReportVersion
from shenban.product.reports.repository import content_hash
from shenban.product.reports.source import ReportSource
from shenban.product.responses import ApiReply
from tests.product.report_exports.support import ReportExportCase
from tests.product.reports.test_review import install_qualifications


class ReportCapabilityTests(ReportExportCase):
    def _capability_rules(self, snapshot: ScaleSnapshot) -> tuple[CapabilityRule, ...]:
        first, second = snapshot.questions
        return (
            CapabilityRule(
                metric="pronunciationClarity",
                question_ids=(first.question_id,),
                minimum_sample_count=1,
                aggregation=ScaleAggregation(method="mean", missing_optional="exclude"),
            ),
            CapabilityRule(
                metric="wordExpression",
                question_ids=(second.question_id,),
                minimum_sample_count=1,
                aggregation=ScaleAggregation(method="sum", missing_optional="reject"),
            ),
        )

    @property
    def report_path(self) -> str:
        return f"/api/v1/reports/{self.report_id}"

    def save(self, conclusion: str, revision: int) -> ReportVersion:
        response = self.staff.client.patch(
            self.report_path + "/draft",
            json={"conclusion": conclusion, "expectedRevision": revision},
            headers=self.staff.headers(self.org_id),
        )
        self.assertEqual(response.status_code, 200, response.text)
        return ApiReply[ReportVersion].model_validate_json(response.content).data

    def approve(self, report: ReportVersion) -> ReportVersion:
        for action, user in (("submit", self.staff), ("approve", self.reviewer)):
            response = user.client.post(
                self.report_path + "/review",
                json={"version": report.version, "expectedRevision": report.revision, "action": action},
                headers=user.headers(self.org_id),
            )
            self.assertEqual(response.status_code, 200, response.text)
            report = ApiReply[ReportVersion].model_validate_json(response.content).data
        return report

    def sign(self, approved: ReportVersion) -> ReportVersion:
        response = self.signer.client.post(
            self.report_path + "/sign",
            json={
                "version": approved.version,
                "expectedRevision": approved.revision,
                "snapshotHash": approved.snapshot_hash,
            },
            headers=self.signer.headers(self.org_id),
        )
        self.assertEqual(response.status_code, 200, response.text)
        return ApiReply[ReportVersion].model_validate_json(response.content).data

    def family_version(self, report: ReportVersion) -> ReportVersion:
        response = self.family.client.get(f"/api/v1/report-versions/{report.report_version_id}")
        self.assertEqual(response.status_code, 200, response.text)
        return ApiReply[ReportVersion].model_validate_json(response.content).data

    def assert_exported_scores(self, report: ReportVersion) -> None:
        exports = "/api/v1/exports"
        response = self.family.client.post(
            exports,
            json={
                "resourceType": "report_versions",
                "childId": str(report.child_id),
                "filters": {"reportVersionId": str(report.report_version_id)},
                "format": "json",
                "purpose": "核对隔离测试的签发分项",
            },
            headers=self.family.headers(),
        )
        self.assertEqual(response.status_code, 202, response.text)
        export_id = response.json()["data"]["exportId"]
        self.assertEqual(self.process_one(), export_id)
        download = self.family.client.get(f"{exports}/{export_id}/download")
        self.assertEqual(download.status_code, 200, download.text)
        snapshot = download.json()["report"]
        self.assertEqual(snapshot["reportVersionId"], str(report.report_version_id))
        self.assertEqual(snapshot["scores"], [score.model_dump(mode="json", by_alias=True) for score in report.scores])

    def test_approved_capabilities_are_frozen_in_the_new_version_and_legacy_signatures_stay_readable(self) -> None:
        initial = self.staff.client.get(self.report_path + "/draft", headers=self.org_headers)
        self.assertEqual(initial.status_code, 200, initial.text)
        draft = ApiReply[ReportVersion].model_validate_json(initial.content).data
        self.assertEqual(
            [(score.key, score.value, score.method, score.sample_count) for score in draft.scores],
            [
                ("assessmentScore", 1.5, None, 2),
                ("pronunciationClarity", 1, "mean", 1),
                ("wordExpression", 2, "sum", 1),
            ],
        )
        self.assertEqual(
            draft.scores[2].calculation_version,
            f"assessment-capability-score/v1/{self.scale.scale_version_id}/wordExpression/sum",
        )

        initialize = ReportSource.initial_version

        def legacy_projection(source: ReportSource) -> ReportVersion:
            original = initialize(source)
            return original.model_copy(update={"scores": original.scores[:1]})

        install_qualifications(self)
        with patch.object(ReportSource, "initial_version", legacy_projection):
            legacy = self.save("隔离测试中的初次观察", draft.revision)
            approved = self.approve(legacy)

        signed_original = self.sign(approved)
        self.assertEqual(signed_original.scores, draft.scores[:1])
        old_projection = self.family_version(signed_original)
        self.assertEqual(old_projection.snapshot_hash, content_hash(old_projection))

        corrected = self.save("隔离测试中的更正观察", signed_original.revision)
        self.assertEqual((corrected.version, corrected.scores, corrected.snapshot_hash), (2, draft.scores, None))
        self.assertNotEqual(corrected.report_version_id, signed_original.report_version_id)
        new_signature = self.sign(self.approve(corrected))
        new_projection = self.family_version(new_signature)
        self.assertEqual(new_projection.scores, draft.scores)
        self.assertEqual(new_projection.snapshot_hash, content_hash(new_projection))
        self.assertEqual(self.family_version(signed_original), old_projection)
        self.allow_exports(600)
        self.assert_exported_scores(old_projection)
        self.assert_exported_scores(new_projection)
