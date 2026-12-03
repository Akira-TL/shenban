import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, TypedDict
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import UUID

from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError
from shenban.product.report_exports.policy import ReportExportPolicy

POLICIES_ENV = "SHENBAN_REPORT_EXPORT_POLICIES_PATH"


class PDFApprovalMaterial(TypedDict):
    layoutId: Literal["rehabilitation-support-v1"]
    layoutApprovalRef: str
    fontPath: str


class ApprovalMaterial(TypedDict):
    orgId: str
    policyRef: str
    policyRevision: int
    validFrom: str
    expiresAt: str
    purpose: Literal["rehabilitation_support_record"]
    ttlSeconds: int
    pdf: PDFApprovalMaterial | None


class ReportExportPolicyTest(TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory(prefix="shenban-report-exports-")
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "approvals.json"
        self.policy = ReportExportPolicy(ProductSettings(report_export_policies_path=self.path))
        self.org_id, self.policy_ref = UUID(int=1), UUID(int=2)
        self.now = datetime(2026, 12, 3, 8, tzinfo=UTC)

    def approval(self) -> ApprovalMaterial:
        return ApprovalMaterial(
            orgId=str(self.org_id),
            policyRef=str(self.policy_ref),
            policyRevision=3,
            validFrom="2026-12-03T16:00:00+08:00",
            expiresAt="2026-12-06T17:00:00+08:00",
            purpose="rehabilitation_support_record",
            ttlSeconds=172801,
            pdf=None,
        )

    def write(self, payload: str, mode: int = 0o400) -> None:
        incoming = self.path.with_suffix(".incoming")
        with incoming.open("x", encoding="utf-8") as stream:
            stream.write(payload)
        incoming.chmod(mode)
        incoming.replace(self.path)

    def pdf_approval(self) -> PDFApprovalMaterial:
        return PDFApprovalMaterial(
            layoutId="rehabilitation-support-v1",
            layoutApprovalRef=str(UUID(int=7)),
            fontPath=str(self.path.with_name("approved-font.ttf")),
        )

    def assert_unavailable(
        self, *, policy: ReportExportPolicy | None = None, org_id: UUID | None = None, now: datetime | None = None
    ) -> None:
        with self.assertRaises(ProductError) as caught:
            (policy or self.policy).require(org_id or self.org_id, now or self.now)
        self.assertEqual((caught.exception.status, caught.exception.code), (503, "EXPORT_POLICY_UNAVAILABLE"))
        self.assertNotIn(str(self.path), caught.exception.message)

    def test_valid_retention_approval_allows_json_with_the_approved_duration(self) -> None:
        self.write(json.dumps({"approvals": [self.approval()]}))

        approval = self.policy.require(self.org_id, self.now)

        self.assertEqual(approval.policy_ref, self.policy_ref)
        self.assertEqual(approval.policy_revision, 3)
        self.assertEqual(approval.expires_at, datetime(2026, 12, 6, 9, tzinfo=UTC))
        self.assertEqual(approval.ttl_seconds, 172801)
        self.assertIsNone(approval.pdf)

    def test_returns_the_approved_pdf_layout_reference_and_font_path(self) -> None:
        material = self.approval()
        material["pdf"] = self.pdf_approval()
        self.write(json.dumps({"approvals": [material]}), mode=0o440)

        pdf = self.policy.require(self.org_id, self.now).pdf

        assert pdf is not None
        self.assertEqual(pdf.layout_id, "rehabilitation-support-v1")
        self.assertEqual(pdf.layout_approval_ref, UUID(int=7))
        self.assertEqual(pdf.font_path, self.path.with_name("approved-font.ttf"))

    def test_missing_configuration_or_missing_file_keeps_exports_unavailable(self) -> None:
        self.assertIsNone(ProductSettings().report_export_policies_path)
        for value, expected in (({}, None), ({POLICIES_ENV: ""}, None), ({POLICIES_ENV: str(self.path)}, self.path)):
            with self.subTest(value=value), patch.dict(os.environ, value, clear=True):
                settings = ProductSettings.from_environment()
                self.assertEqual(settings.report_export_policies_path, expected)
                self.assert_unavailable(policy=ReportExportPolicy(settings))
        self.assertFalse(self.path.exists())

        self.write(json.dumps({"approvals": [self.approval()]}))
        with patch.dict(os.environ, {POLICIES_ENV: str(self.path)}, clear=True):
            configured = ReportExportPolicy(ProductSettings.from_environment())
            self.assertEqual(configured.require(self.org_id, self.now).policy_ref, self.policy_ref)

    def test_selects_only_the_exact_organization(self) -> None:
        other = self.approval()
        other["orgId"], other["policyRef"] = str(UUID(int=4)), str(UUID(int=5))
        self.write(json.dumps({"approvals": [other, self.approval()]}))

        self.assertEqual(self.policy.require(self.org_id, self.now).policy_ref, self.policy_ref)
        self.assert_unavailable(org_id=UUID(int=6))

    def test_approval_validity_includes_the_start_and_excludes_the_end(self) -> None:
        self.write(json.dumps({"approvals": [self.approval()]}))
        end = datetime(2026, 12, 6, 9, tzinfo=UTC)
        step = timedelta(microseconds=1)

        self.policy.require(self.org_id, self.now)
        self.policy.require(self.org_id, end - step)
        self.assert_unavailable(now=self.now - step)
        self.assert_unavailable(now=end)
        self.assert_unavailable(now=self.now.replace(tzinfo=None))

    def test_replaced_or_removed_material_does_not_leave_an_approval_active(self) -> None:
        self.write(json.dumps({"approvals": [self.approval()]}))
        self.policy.require(self.org_id, self.now)

        self.write(json.dumps({"approvals": []}))
        self.assert_unavailable()
        self.path.unlink()
        self.assert_unavailable()

    def test_rejects_invalid_retention_fields(self) -> None:
        material = self.approval()
        for key, value in (
            ("orgId", "all"),
            ("policyRef", str(UUID(int=0))),
            ("policyRevision", "3"),
            ("policyRevision", 0),
            ("ttlSeconds", True),
            ("ttlSeconds", 30.0),
            ("ttlSeconds", -1),
            ("validFrom", 1796284800),
            ("expiresAt", "2026-12-06T09:00:00"),
            ("expiresAt", material["validFrom"]),
            ("purpose", "another_purpose"),
            ("extra", "unexpected"),
        ):
            with self.subTest(key=key, value=value):
                self.write(json.dumps({"approvals": [{**material, key: value}]}))
                self.assert_unavailable()

    def test_rejects_unapproved_pdf_layout_references_and_paths(self) -> None:
        material = self.approval()
        pdf = self.pdf_approval()
        for key, value in (
            ("layoutId", "another-layout"),
            ("layoutApprovalRef", str(UUID(int=0))),
            ("fontPath", "relative.ttf"),
            ("fontPath", "/font\x00.ttf"),
        ):
            with self.subTest(key=key, value=value):
                self.write(json.dumps({"approvals": [{**material, "pdf": {**pdf, key: value}}]}))
                self.assert_unavailable()

    def test_rejects_duplicate_organizations_duplicate_keys_and_noncontract_keys(self) -> None:
        material = self.approval()
        payload = json.dumps({"approvals": [material]})
        for invalid in (
            json.dumps({"approvals": [material, {**material, "policyRevision": 4}]}),
            payload.replace('"ttlSeconds":', '"ttlSeconds": 1, "ttlSeconds":', 1),
            payload.replace('"policyRef":', '"policy_ref":', 1),
            payload.replace(', "pdf": null', "", 1),
        ):
            with self.subTest(invalid=invalid):
                self.write(invalid)
                self.assert_unavailable()

    def test_untrusted_file_modes_symlinks_and_oversized_files_are_rejected(self) -> None:
        payload = json.dumps({"approvals": [self.approval()]})
        for mode in (0o660, 0o404):
            with self.subTest(mode=mode):
                self.write(payload, mode=mode)
                self.assert_unavailable()

        self.write(payload + " " * (1024 * 1024))
        self.assert_unavailable()

        self.write(payload)
        target = self.path.rename(self.path.with_name("real-approvals.json"))
        self.path.symlink_to(target)
        self.assert_unavailable()

    @skipUnless(Path("/proc/self/fd").is_dir(), "当前平台无法检查进程打开的文件描述符")
    def test_rejects_a_directory_without_leaving_it_open(self) -> None:
        self.path.mkdir()
        descriptors = Path("/proc/self/fd")
        before = len(list(descriptors.iterdir()))

        self.assert_unavailable()

        self.assertEqual(len(list(descriptors.iterdir())), before)
