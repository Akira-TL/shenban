from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from shenban.product.assessment_scales.models import CapabilityRule, ScaleAggregation, ScaleSnapshot
from shenban.product.database import connect
from shenban.product.reports.models import ReportVersion
from shenban.product.reports.repository import content_hash
from shenban.product.reports.source import ReportSource
from shenban.product.responses import ApiReply
from shenban.product.trends.models import ChildTrends
from tests.product.report_exports.support import ReportExportCase
from tests.product.reports.test_review import install_qualifications


class ReportCapabilityCase(ReportExportCase):
    initial_time = datetime(2026, 12, 1, 15, 59, 59, tzinfo=UTC)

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


class ReportCapabilityTests(ReportCapabilityCase):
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

        child_path = f"/api/v1/children/{draft.child_id}"
        dates = {"start": draft.period.start.isoformat(), "end": draft.period.end.isoformat()}
        analysis = self.family.client.get(f"{child_path}/analysis", params=dates)
        self.assertEqual(analysis.status_code, 200, analysis.text)
        analyzed = analysis.json()["data"]
        self.assertEqual(analyzed["sampleCount"], 0)
        trend = self.family.client.get(
            f"{child_path}/trends",
            params={**dates, "granularity": "week", "metricKeys": ["pronunciationClarity", "expressionAbility"]},
        )
        self.assertEqual(trend.status_code, 200, trend.text)
        displayed = ApiReply[ChildTrends].model_validate_json(trend.content).data
        self.assertEqual(displayed.period.model_dump(mode="json", by_alias=True), analyzed["period"])
        self.assertEqual(displayed.child_id, draft.child_id)
        self.assertEqual(
            [
                (point.assessment_source.metric, point.value, point.sample_count, point.report_count)
                for point in displayed.series
                if point.assessment_source is not None
            ],
            [("pronunciationClarity", 1, 1, 1), ("wordExpression", 2, 1, 1)],
        )

    def test_trend_uses_only_authorized_reports_through_the_selected_assessment_day(self) -> None:
        self.enterContext(
            patch(
                "shenban.product.trends.service.read_training_facts",
                side_effect=AssertionError("报告能力趋势不应读取训练任务"),
            )
        )
        child = self.family.child.child_id
        path = f"/api/v1/children/{child}/trends"
        draft_query = {"reportVersionId": self.report_id, "granularity": "week"}
        preflight = self.staff.client.get(path, params=draft_query, headers=self.org_headers)
        self.assertEqual(preflight.status_code, 200, preflight.text)
        self.assertEqual(preflight.json()["data"]["series"], [])
        self.assertEqual(self.staff.client.get(path, headers=self.org_headers).status_code, 403)

        install_qualifications(self)
        signed = self.sign(self.approve(self.save("起点用于隔离验证", 1)))
        anchor = str(signed.report_version_id)
        day = signed.period.end
        query = {"reportVersionId": anchor, "granularity": "week"}
        exact = self.staff.client.get(path, params=query, headers=self.org_headers)
        self.assertEqual(exact.status_code, 200, exact.text)
        data = exact.json()["data"]
        self.assertEqual(data["reportVersionId"], anchor)
        self.assertEqual(data["childId"], child)
        self.assertEqual(data["period"]["end"], day.isoformat())
        self.assertEqual(data["period"]["timezone"], signed.period.tz)
        self.assertEqual(
            [(item["key"], item["current"]["value"], item["current"]["reportCount"]) for item in data["comparison"]],
            [("pronunciationClarity", 1.0, 1), ("expressionAbility", 2.0, 1)],
        )
        self.assertEqual(self.staff.client.get(path, params=query).status_code, 422)
        for wrong_path, headers in (
            (path, {"X-Organization-ID": str(uuid4())}),
            (f"/api/v1/children/{uuid4()}/trends", self.org_headers),
        ):
            denied = self.staff.client.get(wrong_path, params=query, headers=headers)
            self.assertEqual(denied.status_code, 404, denied.text)
            self.assertNotIn("data", denied.json())
        for extra in (
            {"metricKeys": "trainingDuration"},
            {"start": day.isoformat(), "end": (day + timedelta(days=1)).isoformat()},
        ):
            invalid = self.staff.client.get(path, params={**query, **extra}, headers=self.org_headers)
            self.assertEqual(invalid.status_code, 422, invalid.text)

        self.now += timedelta(seconds=2)
        self.assessment_id = self.create_task(self.scale)
        self.report_id = self._complete_assessment()
        install_qualifications(self)
        later = self.sign(self.approve(self.save("次日评估用于隔离验证", 1)))
        self.assertEqual(later.period.end, day + timedelta(days=1))

        past = self.staff.client.get(path, params=query, headers=self.org_headers)
        self.assertEqual(past.status_code, 200, past.text)
        self.assertEqual([item["current"]["reportCount"] for item in past.json()["data"]["comparison"]], [1, 1])
        present = self.staff.client.get(
            path, params={**query, "reportVersionId": str(later.report_version_id)}, headers=self.org_headers
        )
        self.assertEqual(present.status_code, 200, present.text)
        self.assertEqual([item["current"]["reportCount"] for item in present.json()["data"]["comparison"]], [2, 2])

        with connect(self.settings) as conn:
            consent = conn.execute(
                "SELECT consent_id,revision FROM product_consents WHERE child_id=? AND purpose='service'", (child,)
            ).fetchone()
        assert consent is not None
        revoked = self.family.client.post(
            f"/api/v1/consents/{consent[0]}/revoke",
            json={"reason": "验证报告趋势撤回后失效", "expectedRevision": consent[1]},
            headers=self.family.headers(),
        )
        self.assertEqual(revoked.status_code, 200, revoked.text)
        unavailable = self.staff.client.get(path, params=query, headers=self.org_headers)
        self.assertIn(unavailable.status_code, (403, 404))
        self.assertNotIn("data", unavailable.json())
