import json
import os
import sys
from collections.abc import Mapping
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TypedDict
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError
from shenban.product.organization_metrics.export_policy import (
    OrganizationMetricsExportApproval,
    OrganizationMetricsExportApprovals,
    OrganizationMetricsExportPolicy,
    main,
)

POLICIES_ENV = "SHENBAN_ORGANIZATION_EXPORT_POLICIES_PATH"
ORG_ID = UUID(int=1)
POLICY_REF = UUID(int=2)
VALID_FROM = datetime(2026, 12, 4, 8, tzinfo=UTC)
EXPIRES_AT = datetime(2026, 12, 7, 8, tzinfo=UTC)


class ApprovalMaterial(TypedDict):
    orgId: str
    policyRef: str
    policyRevision: int
    purpose: str
    ttlSeconds: int
    validFrom: str
    expiresAt: str


class OrganizationExportSettingsTest(TestCase):
    def test_reads_the_organization_export_approval_path_from_the_environment(self) -> None:
        with TemporaryDirectory(prefix="shenban-organization-export-") as directory:
            path = Path(directory) / "approvals.json"
            with patch.dict(os.environ, {POLICIES_ENV: str(path)}, clear=True):
                self.assertEqual(ProductSettings.from_environment().organization_export_policies_path, path)


class OrganizationMetricsExportPolicyTest(TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory(prefix="shenban-organization-export-")
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "approvals.json"
        self.policy = OrganizationMetricsExportPolicy(ProductSettings(organization_export_policies_path=self.path))

    def approval(self) -> ApprovalMaterial:
        return ApprovalMaterial(
            orgId=str(ORG_ID),
            policyRef=str(POLICY_REF),
            policyRevision=3,
            purpose="organization_metrics_summary",
            ttlSeconds=3600,
            validFrom="2026-12-04T16:00:00+08:00",
            expiresAt="2026-12-07T08:00:00Z",
        )

    def write_approvals(self, *approvals: Mapping[str, object]) -> None:
        self.path.write_text(json.dumps({"approvals": approvals}), encoding="utf-8")
        self.path.chmod(0o600)

    def assert_unavailable(
        self,
        *,
        policy: OrganizationMetricsExportPolicy | None = None,
        org_id: UUID = ORG_ID,
        now: datetime = VALID_FROM,
    ) -> None:
        with self.assertRaises(ProductError) as caught:
            (policy or self.policy).require(org_id, now)
        self.assertEqual((caught.exception.status, caught.exception.code), (503, "EXPORT_POLICY_UNAVAILABLE"))
        self.assertNotIn(str(self.path), caught.exception.message)

    def run_cli(self, *args: str) -> tuple[int, str, str]:
        stdout, stderr = StringIO(), StringIO()
        with patch.object(sys, "argv", ["export_policy", *args]), redirect_stdout(stdout), redirect_stderr(stderr):
            status = main()
        return status, stdout.getvalue(), stderr.getvalue()

    def test_returns_the_matching_organization_approval(self) -> None:
        other_org, other_ref = UUID(int=4), UUID(int=5)
        other = self.approval()
        other["orgId"], other["policyRef"] = str(other_org), str(other_ref)
        self.write_approvals(other, self.approval())

        approval = self.policy.require(ORG_ID, VALID_FROM)

        self.assertIsInstance(approval, OrganizationMetricsExportApproval)
        self.assertEqual(approval.org_id, ORG_ID)
        self.assertEqual(approval.policy_ref, POLICY_REF)
        self.assertEqual(approval.policy_revision, 3)
        self.assertEqual(approval.purpose, "organization_metrics_summary")
        self.assertEqual(approval.ttl_seconds, 3600)
        self.assertEqual(approval.valid_from, VALID_FROM)
        self.assertEqual(approval.expires_at, EXPIRES_AT)
        self.assertEqual(self.policy.require(other_org, VALID_FROM).policy_ref, other_ref)
        self.assert_unavailable(org_id=UUID(int=6))

    def test_missing_configuration_or_file_has_no_fallback(self) -> None:
        self.assertIsNone(ProductSettings().organization_export_policies_path)
        self.assert_unavailable()

        self.write_approvals(self.approval())
        with patch.dict(os.environ, {"SHENBAN_REPORT_EXPORT_POLICIES_PATH": str(self.path)}, clear=True):
            settings = ProductSettings.from_environment()
            self.assertIsNone(settings.organization_export_policies_path)
            self.assert_unavailable(policy=OrganizationMetricsExportPolicy(settings))

    def test_rejects_an_existing_file_when_configured_with_a_relative_path(self) -> None:
        self.write_approvals(self.approval())
        relative = Path(os.path.relpath(self.path))
        self.assertTrue(relative.is_file())
        policy = OrganizationMetricsExportPolicy(ProductSettings(organization_export_policies_path=relative))

        self.assert_unavailable(policy=policy)
        self.assertEqual(self.run_cli("validate", str(relative))[0], 1)

    def test_rejects_other_export_purposes(self) -> None:
        material = self.approval()
        material["purpose"] = "rehabilitation_support_record"
        self.write_approvals(material)

        self.assert_unavailable()

    def test_includes_the_start_and_excludes_the_expiry(self) -> None:
        self.write_approvals(self.approval())
        tick = timedelta(microseconds=1)

        self.policy.require(ORG_ID, VALID_FROM)
        self.policy.require(ORG_ID, EXPIRES_AT - tick)
        self.assert_unavailable(now=VALID_FROM - tick)
        self.assert_unavailable(now=EXPIRES_AT)
        self.assert_unavailable(now=VALID_FROM.replace(tzinfo=None))

    def test_rejects_invalid_approval_fields(self) -> None:
        for key, value in (
            ("orgId", str(UUID(int=0))),
            ("policyRef", str(UUID(int=0))),
            ("policyRevision", 0),
            ("ttlSeconds", 0),
            ("ttlSeconds", -1),
            ("ttlSeconds", True),
            ("ttlSeconds", 1.5),
            ("ttlSeconds", "3600"),
            ("validFrom", "2026-12-04T16:00:00"),
            ("expiresAt", "2026-12-07T08:00:00"),
            ("expiresAt", "2026-12-04T08:00:00Z"),
        ):
            with self.subTest(key=key, value=value):
                self.write_approvals({**self.approval(), key: value})
                self.assert_unavailable()

    def test_rejects_duplicate_organizations_even_at_different_revisions(self) -> None:
        updated = self.approval()
        updated["policyRevision"] = 4
        self.write_approvals(self.approval(), updated)

        self.assert_unavailable()

    def test_rejects_untrusted_file_permissions(self) -> None:
        self.write_approvals(self.approval())
        for mode in (0o660, 0o604, 0o200):
            with self.subTest(mode=mode):
                self.path.chmod(mode)
                self.assert_unavailable()

    def test_rejects_symlinks_and_directories(self) -> None:
        self.write_approvals(self.approval())
        target = self.path.rename(self.path.with_name("target.json"))
        self.path.symlink_to(target)
        self.assert_unavailable()

        self.path.unlink()
        self.path.mkdir()
        self.assert_unavailable()

    def test_removing_an_approval_takes_effect_on_the_next_lookup(self) -> None:
        self.write_approvals(self.approval())
        self.policy.require(ORG_ID, VALID_FROM)

        self.write_approvals()
        self.assert_unavailable()

    def test_cli_schema_outputs_the_organization_metrics_approval_schema(self) -> None:
        status, stdout, stderr = self.run_cli("schema")

        self.assertEqual((status, stderr), (0, ""))
        self.assertEqual(json.loads(stdout), OrganizationMetricsExportApprovals.model_json_schema())
        self.assertIn('"organization_metrics_summary"', stdout)

    def test_cli_validates_explicit_or_configured_files(self) -> None:
        self.write_approvals(self.approval())
        with patch.dict(os.environ, {POLICIES_ENV: str(self.path.with_suffix(".missing"))}, clear=True):
            self.assertEqual(self.run_cli("validate", str(self.path))[0], 0)
            self.assertEqual(self.run_cli("validate")[0], 1)

        with patch.dict(os.environ, {POLICIES_ENV: str(self.path)}, clear=True):
            self.assertEqual(self.run_cli("validate")[0], 0)
            self.path.chmod(0o644)
            status, stdout, stderr = self.run_cli("validate")
            self.assertEqual((status, stdout), (1, ""))
            self.assertTrue(stderr)
