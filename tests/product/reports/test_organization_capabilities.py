import json
from dataclasses import replace
from datetime import date, timedelta
from functools import cached_property
from pathlib import Path
from sqlite3 import Connection
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi import FastAPI

from shenban.product.access import ProductAccess
from shenban.product.assessment_scales.models import ScaleWithdrawal
from shenban.product.assessment_scales.publisher import LocalAssessmentScalePublisher
from shenban.product.database import ProductSettings, connect
from shenban.product.organization_metrics.aggregation import capability_series
from shenban.product.organization_metrics.exports import SCHEMA, OrganizationExports, scope_digest
from shenban.product.organization_metrics.service import MetricsScope, OrganizationMetricsService
from shenban.product.overview.models import MetricPeriod
from shenban.product.reports.capabilities import CapabilityGroup, CapabilityObservation, confirmed_approval
from shenban.product.trends.windows import period_buckets
from tests.product.reports.test_capabilities import ReportCapabilityCase
from tests.product.reports.test_review import install_qualifications


class OrganizationCapabilityAggregationTests(TestCase):
    def test_same_scale_summary_weights_reports_and_keeps_empty_weeks_empty(self) -> None:
        zone = "Asia/Shanghai"
        start = date(2026, 11, 30)
        end = start + timedelta(days=20)
        period = MetricPeriod(start=start, end=end, timezone=zone)
        windows = tuple(period_buckets(period, "week"))
        scale = CapabilityGroup("pronunciationClarity", uuid4(), 1, "隔离量表", "mean")
        newer = CapabilityGroup("pronunciationClarity", uuid4(), 2, "隔离量表", "mean")
        first, second = uuid4(), uuid4()
        observations = (
            (scale, CapabilityObservation(first, uuid4(), start, 1, 1)),
            (scale, CapabilityObservation(first, uuid4(), start, 5, 2)),
            (scale, CapabilityObservation(second, uuid4(), end, 9, 3)),
            (newer, CapabilityObservation(second, uuid4(), end, -2, 1)),
        )
        original, changed = capability_series(observations, windows, include_summary=True)
        self.assertEqual(original.scale_version_id, scale.scale_version_id)
        assert original.summary is not None
        self.assertEqual(
            original.summary.model_dump(), {"value": 5, "sample_count": 6, "report_count": 3, "child_count": 2}
        )
        self.assertEqual([point.start for point in original.points], [windows[0].start, windows[2].start])
        self.assertTrue(all(point.report_version_id is None for point in original.points))
        self.assertEqual(changed.scale_version_id, newer.scale_version_id)
        self.assertEqual(changed.points[0].value, -2)


class OrganizationExportMigrationTests(TestCase):
    def test_db_adds_retention_binding_without_rewriting_legacy_rows(self) -> None:
        with TemporaryDirectory() as directory:
            settings = ProductSettings(database_path=Path(directory) / "product.sqlite3")
            access = ProductAccess(settings)
            with connect(settings) as conn:
                conn.executescript(SCHEMA)
                conn.execute("ALTER TABLE product_organization_metric_exports DROP COLUMN retention_digest")
                conn.execute(
                    "INSERT INTO product_organization_metric_exports "
                    "VALUES ('legacy','requester','operation','request','scope','payload','receipt','generated')"
                )
            OrganizationExports(OrganizationMetricsService(access))
            OrganizationExports(OrganizationMetricsService(access))
            with connect(settings) as conn:
                row = conn.execute(
                    "SELECT receipt,payload_digest,retention_digest "
                    "FROM product_organization_metric_exports WHERE export_id='legacy'"
                ).fetchone()
                self.assertEqual(row, ("receipt", "payload", None))


class OrganizationCapabilityTests(ReportCapabilityCase):
    @cached_property
    def application(self) -> FastAPI:
        self.group_export_policy_path = self.root / "group-export-approvals.json"
        self.settings = replace(self.settings, organization_export_policies_path=self.group_export_policy_path)
        return super().application

    def approve_retention(self, *, policy_ref: UUID, revision: int = 1) -> None:
        approval = {
            "orgId": self.org_id,
            "policyRef": str(policy_ref),
            "policyRevision": revision,
            "purpose": "organization_metrics_summary",
            "ttlSeconds": 120,
            "validFrom": (self.now - timedelta(minutes=1)).isoformat(),
            "expiresAt": (self.now + timedelta(hours=1)).isoformat(),
        }
        self.group_export_policy_path.write_text(json.dumps({"approvals": [approval]}), encoding="utf-8")
        self.group_export_policy_path.chmod(0o600)

    def create_group(self, name: str, children: list[str]) -> str:
        group_id = str(uuid4())
        result = self.admin.client.put(
            f"/api/v1/organizations/{self.org_id}/groups/{group_id}",
            json={"name": name, "childIds": children, "expectedRevision": 0},
            headers=self.admin.headers(self.org_id),
        )
        self.assertEqual(result.status_code, 201, result.text)
        return group_id

    def test_group_capabilities_and_export_follow_report_scope_and_approval(self) -> None:
        child = self.family.child.child_id
        group_id = self.create_group("有评估的班组", [child])
        empty_group = self.create_group("无评估的班组", [])
        day = self.now.date().isoformat()
        metrics = f"/api/v1/organizations/{self.org_id}/metrics"
        params = {"groupId": group_id, "start": day, "end": day, "granularity": "day"}
        export = {
            "resourceType": "organization_metrics",
            "filters": {**params, "orgId": self.org_id},
            "format": "json",
            "purpose": "核对隔离工程样本的群组趋势",
        }
        unapproved = self.staff.client.post("/api/v1/exports", json=export, headers=self.staff.headers(self.org_id))
        self.assertEqual(unapproved.status_code, 503, unapproved.text)
        self.assertEqual(unapproved.json()["error"]["code"], "EXPORT_POLICY_UNAVAILABLE")
        self.approve_retention(policy_ref=uuid4())

        def stored_legacy_digest(conn: Connection, scope: MetricsScope, *, include_capabilities: bool = False) -> str:
            return scope_digest(conn, scope)

        with patch("shenban.product.organization_metrics.exports.scope_digest", side_effect=stored_legacy_digest):
            legacy = self.staff.client.post("/api/v1/exports", json=export, headers=self.staff.headers(self.org_id))
        self.assertEqual(legacy.status_code, 202, legacy.text)
        old_export = legacy.json()["data"]["exportId"]

        install_qualifications(self)
        signed = self.sign(self.approve(self.save("组内隔离测试的两项评估", 1)))
        viewed = self.staff.client.get(metrics, params=params, headers=self.org_headers)
        self.assertEqual(viewed.status_code, 200, viewed.text)
        data = viewed.json()["data"]
        self.assertEqual(data["authorizedChildCount"], 0)
        self.assertIsNone(data["metrics"][0]["value"])
        series = data["capabilitySeries"]
        self.assertEqual([item["metric"] for item in series], ["pronunciationClarity", "wordExpression"])
        for item, expected in zip(series, (1, 2), strict=True):
            self.assertEqual(item["scaleVersionId"], str(self.scale.scale_version_id))
            self.assertEqual(item["calculationVersion"], "arithmetic-mean-per-report-v1")
            measures = {"value": expected, "sampleCount": 1, "reportCount": 1, "childCount": 1}
            self.assertEqual(item["summary"], measures)
            self.assertEqual(item["points"], [{**measures, "start": day, "end": day, "reportVersionId": None}])
        therapist = self.staff.client.get(
            f"/api/v1/organizations/{self.org_id}/therapist-capability-trends",
            params={"childId": child},
            headers=self.org_headers,
        )
        self.assertEqual(therapist.status_code, 200, therapist.text)
        individual = therapist.json()["data"]["series"]
        self.assertEqual([item["points"][0]["value"] for item in individual], [1, 2])
        for item in individual:
            self.assertNotIn("summary", item)
            self.assertNotIn("calculationVersion", item)
            self.assertEqual(item["points"][0]["reportVersionId"], str(signed.report_version_id))
        other = self.staff.client.get(metrics, params={**params, "groupId": empty_group}, headers=self.org_headers)
        self.assertEqual(other.status_code, 200, other.text)
        self.assertNotIn("capabilitySeries", other.json()["data"])

        old = self.staff.client.get(f"/api/v1/exports/{old_export}/download", headers=self.org_headers)
        self.assertEqual(old.status_code, 200, old.text)
        self.assertNotIn("capabilitySeries", old.json()["current"])
        created = self.staff.client.post("/api/v1/exports", json=export, headers=self.staff.headers(self.org_id))
        self.assertEqual(created.status_code, 202, created.text)
        export_id = created.json()["data"]["exportId"]
        download = f"/api/v1/exports/{export_id}/download"
        artifact = self.staff.client.get(download, headers=self.org_headers)
        self.assertEqual(artifact.status_code, 200, artifact.text)
        self.assertEqual(artifact.json()["current"]["capabilitySeries"], series)

        with connect(self.settings) as conn:
            self.assertIsNotNone(confirmed_approval(conn, self.scale.scale_version_id, self.now))
            self.assertIsNone(
                confirmed_approval(
                    conn, self.scale.scale_version_id, self.now, eligibility_at=self.now + timedelta(days=8)
                )
            )
        publisher = LocalAssessmentScalePublisher(self.settings, lambda: self.now)
        publisher.withdraw(
            ScaleWithdrawal(
                scale_version_id=self.scale.scale_version_id,
                withdrawn_by=uuid4(),
                reason="隔离测试撤下适用的能力量表",
            )
        )
        changed = self.staff.client.get(download, headers=self.org_headers)
        self.assertEqual(changed.status_code, 409, changed.text)
        self.assertEqual(changed.json()["error"]["code"], "REVISION_CONFLICT")

        with connect(self.settings) as conn:
            consent = conn.execute(
                "SELECT consent_id,revision FROM product_consents WHERE child_id=? AND purpose='service'", (child,)
            ).fetchone()
        assert consent is not None
        revoked = self.family.client.post(
            f"/api/v1/consents/{consent[0]}/revoke",
            json={"reason": "核对群组报告权限撤回", "expectedRevision": consent[1]},
            headers=self.family.headers(),
        )
        self.assertEqual(revoked.status_code, 200, revoked.text)
        denied = self.staff.client.get(download, headers=self.org_headers)
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertNotIn("data", denied.json())

    def test_formal_export_retains_its_original_approval_and_still_expires(self) -> None:
        day = self.now.date().isoformat()
        route = "/api/v1/exports"
        body = {
            "resourceType": "organization_metrics",
            "filters": {"orgId": self.org_id, "start": day, "end": day, "granularity": "day"},
            "format": "json",
            "purpose": "隔离测试群组汇总留存",
        }
        policy_id = uuid4()
        self.approve_retention(policy_ref=policy_id)
        key = self.staff.headers(self.org_id)
        first = self.staff.client.post(route, json=body, headers=key)
        self.assertEqual(first.status_code, 202, first.text)
        receipt = first.json()["data"]
        self.assertEqual(receipt["expiresAt"], (self.now + timedelta(seconds=120)).isoformat().replace("+00:00", "Z"))
        retry = self.staff.client.post(route, json=body, headers=key)
        self.assertEqual(retry.status_code, 202, retry.text)
        self.assertEqual(retry.json()["data"], receipt)
        original = f"{route}/{receipt['exportId']}"
        self.assertEqual(self.staff.client.get(f"{original}/download", headers=self.org_headers).status_code, 200)

        self.approve_retention(policy_ref=policy_id, revision=2)
        wrong_approval = self.staff.client.get(f"{original}/download", headers=self.org_headers)
        self.assertEqual(wrong_approval.status_code, 403, wrong_approval.text)
        refused_retry = self.staff.client.post(route, json=body, headers=key)
        self.assertEqual(refused_retry.status_code, 403, refused_retry.text)

        newer = self.staff.client.post(route, json=body, headers=self.staff.headers(self.org_id))
        self.assertEqual(newer.status_code, 202, newer.text)
        replacement = f"{route}/{newer.json()['data']['exportId']}"
        self.group_export_policy_path.unlink()
        revoked = self.staff.client.get(f"{replacement}/download", headers=self.org_headers)
        self.assertEqual(revoked.status_code, 503, revoked.text)
        self.assertEqual(revoked.json()["error"]["code"], "EXPORT_POLICY_UNAVAILABLE")

        self.now += timedelta(seconds=121)
        status = self.staff.client.get(replacement, headers=self.org_headers)
        self.assertEqual(status.status_code, 200, status.text)
        self.assertEqual(status.json()["data"]["status"], "expired")
        expired = self.staff.client.get(f"{replacement}/download", headers=self.org_headers)
        self.assertEqual(expired.status_code, 410, expired.text)
