import json
import os
import stat
import unittest
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TypedDict
from unittest.mock import patch
from uuid import UUID, uuid4

from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError
from shenban.product.identity.models import IdentityView, Role
from shenban.product.report_authority.models import ReportAction
from shenban.product.report_authority.policy import ReportAuthority

APPROVALS_ENV = "SHENBAN_REPORT_APPROVALS_PATH"
TEST_PROVIDER = "https://report-authority.invalid"


class QualificationMaterial(TypedDict):
    validFrom: str
    expiresAt: str
    qualificationRef: str
    userId: str
    identityProvider: str
    identitySubject: str
    actions: list[ReportAction]


class ApprovalMaterial(TypedDict):
    validFrom: str
    expiresAt: str
    orgId: str
    policyRef: str
    policyRevision: int
    purpose: str
    qualifications: list[QualificationMaterial]


class ReportAuthorityTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory(prefix="shenban-report-authority-")
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "approvals.json"
        self.settings = ProductSettings(
            database_path=self.path.with_name("isolated.sqlite3"), report_approvals_path=self.path
        )
        self.authority = ReportAuthority(self.settings)
        self.org_id, self.policy_ref, self.review_ref, self.sign_ref = (uuid4() for _ in range(4))
        self.now = datetime(2026, 12, 3, 8, tzinfo=UTC)
        self.reviewer = self.actor()
        self.signer = self.actor()

    def actor(self) -> IdentityView:
        return IdentityView(
            user_id=str(uuid4()),
            identity_provider=TEST_PROVIDER,
            identity_subject=f"isolated-{uuid4()}",
            display_name="隔离测试账号",
            verified_at=self.now - timedelta(days=2),
            roles=(Role.THERAPIST,),
        )

    def entry(self, actor: IdentityView, reference: UUID, action: ReportAction) -> QualificationMaterial:
        return QualificationMaterial(
            validFrom=(self.now - timedelta(hours=2)).isoformat(),
            expiresAt=(self.now + timedelta(hours=2)).isoformat(),
            qualificationRef=str(reference),
            userId=actor.user_id,
            identityProvider=actor.identity_provider,
            identitySubject=actor.identity_subject,
            actions=[action],
        )

    def approval(self) -> ApprovalMaterial:
        return ApprovalMaterial(
            validFrom=(self.now - timedelta(days=1)).isoformat(),
            expiresAt=(self.now + timedelta(days=1)).isoformat(),
            orgId=str(self.org_id),
            policyRef=str(self.policy_ref),
            policyRevision=3,
            purpose="rehabilitation_support_record",
            qualifications=[self.entry(self.reviewer, self.review_ref, "review")],
        )

    def write(self, payload: str, mode: int = 0o400) -> None:
        staging = self.path.with_suffix(".incoming")
        with staging.open("x", encoding="utf-8") as stream:
            stream.write(payload)
        staging.chmod(mode)
        staging.replace(self.path)

    def assert_unavailable(self, authority: ReportAuthority) -> None:
        self.assertFalse(authority.available(self.reviewer, self.org_id, "review", self.now))
        with self.assertRaises(ProductError) as caught:
            authority.require(self.reviewer, self.org_id, "review", self.now)
        self.assertEqual((caught.exception.status, caught.exception.code), (503, "SERVICE_UNAVAILABLE"))
        self.assertNotIn(str(self.path), caught.exception.message)
        self.assertNotIn(self.reviewer.identity_subject, caught.exception.message)

    def test_configuration_is_opt_in_and_read_only(self) -> None:
        self.assertIsNone(ProductSettings().report_approvals_path)
        for value, expected in (({}, None), ({APPROVALS_ENV: ""}, None), ({APPROVALS_ENV: str(self.path)}, self.path)):
            with patch.dict(os.environ, value, clear=True):
                settings = ProductSettings.from_environment()
            self.assertEqual(settings.report_approvals_path, expected)
            self.assert_unavailable(ReportAuthority(replace(settings, database_path=self.settings.database_path)))
        self.assertFalse(self.path.exists())
        self.assertFalse(self.settings.database_path.exists())

        self.write(json.dumps({"approvals": [self.approval()]}), mode=0o440)
        result = self.authority.require(self.reviewer, self.org_id, "review", self.now)
        self.assertEqual(
            (result.policy_ref, result.policy_revision, result.qualification_ref), (self.policy_ref, 3, self.review_ref)
        )
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o440)
        self.assertFalse(self.settings.database_path.exists())

    def test_policy_binds_each_action_to_the_org_and_complete_identity(self) -> None:
        approval = self.approval()
        approval["qualifications"].append(self.entry(self.signer, self.sign_ref, "sign"))
        self.write(json.dumps({"approvals": [approval]}))
        self.assertTrue(self.authority.available(self.reviewer, self.org_id, "review", self.now))
        self.assertTrue(self.authority.available(self.signer, self.org_id, "sign", self.now))
        self.assertEqual(
            self.authority.require(self.signer, self.org_id, "sign", self.now).qualification_ref, self.sign_ref
        )
        self.assertFalse(self.authority.available(self.reviewer, self.org_id, "sign", self.now))
        self.assertFalse(self.authority.available(self.signer, self.org_id, "review", self.now))
        self.assertFalse(self.authority.available(self.reviewer, uuid4(), "review", self.now))
        for update in (
            {"user_id": self.signer.user_id},
            {"identity_provider": "https://different-provider.invalid"},
            {"identity_subject": self.signer.identity_subject},
            {"status": "suspended"},
            {"verified_at": None},
            {"verified_at": self.now + timedelta(seconds=1)},
        ):
            with self.subTest(field=next(iter(update))), self.assertRaises(ProductError) as caught:
                self.authority.require(self.reviewer.model_copy(update=update), self.org_id, "review", self.now)
            self.assertEqual((caught.exception.status, caught.exception.code), (403, "GRANT_DENIED"))

    def test_known_local_research_identity_cannot_use_even_a_matching_config(self) -> None:
        local = self.reviewer.model_copy(update={"identity_provider": "local_research"})
        approval = self.approval()
        approval["qualifications"].append(self.entry(local, uuid4(), "review"))
        self.write(json.dumps({"approvals": [approval]}))
        authority = ReportAuthority(replace(self.settings, allow_synthetic_data=True))
        self.assertFalse(authority.available(local, self.org_id, "review", self.now))
        with self.assertRaises(ProductError) as caught:
            authority.require(local, self.org_id, "review", self.now)
        self.assertEqual((caught.exception.status, caught.exception.code), (403, "GRANT_DENIED"))
        self.assert_unavailable(authority)

    def test_policy_and_qualification_both_have_inclusive_start_and_exclusive_end(self) -> None:
        for level in ("组织审批", "人员资格"):
            with self.subTest(level=level):
                approval = self.approval()
                window = approval if level == "组织审批" else approval["qualifications"][0]
                local_offset = timezone(timedelta(hours=8))
                end = self.now + timedelta(minutes=1)
                window["validFrom"] = self.now.astimezone(local_offset).isoformat()
                window["expiresAt"] = end.astimezone(local_offset).isoformat()
                self.write(json.dumps({"approvals": [approval]}))
                self.assertFalse(
                    self.authority.available(self.reviewer, self.org_id, "review", self.now - timedelta(seconds=1))
                )
                self.assertTrue(self.authority.available(self.reviewer, self.org_id, "review", self.now))
                self.assertFalse(self.authority.available(self.reviewer, self.org_id, "review", end))
                self.assertFalse(
                    self.authority.available(self.reviewer, self.org_id, "review", self.now.replace(tzinfo=None))
                )

    def test_changed_or_removed_file_never_reuses_old_qualification(self) -> None:
        approval = self.approval()
        self.write(json.dumps({"approvals": [approval]}))
        self.assertTrue(self.authority.available(self.reviewer, self.org_id, "review", self.now))
        approval["policyRevision"] += 1
        approval["qualifications"] = [self.entry(self.signer, self.sign_ref, "sign")]
        self.write(json.dumps({"approvals": [approval]}))
        self.assertFalse(self.authority.available(self.reviewer, self.org_id, "review", self.now))
        self.assertEqual(self.authority.require(self.signer, self.org_id, "sign", self.now).policy_revision, 4)
        self.path.unlink()
        self.assert_unavailable(self.authority)
        self.assertFalse(self.authority.available(self.signer, self.org_id, "sign", self.now))

    def test_invalid_fields_and_ambiguous_organizations_fail_closed(self) -> None:
        approval = self.approval()
        valid = json.dumps({"approvals": [approval]})
        replacements = (
            ('"policyRevision": 3', '"policyRevision": true'),
            ('"policyRevision": 3', '"policyRevision": "3"'),
            ('"policyRevision": 3', '"policyRevision": 0'),
            ('"policyRevision": 3', '"policyRevision": 3, "policyRevision": 4'),
            ('"rehabilitation_support_record"', '"diagnosis"'),
            (str(self.org_id), "unknown-organization"),
            (str(self.policy_ref), str(UUID(int=0))),
            (str(self.review_ref), "unresolved-reference"),
            (str(self.reviewer.user_id), "missing-user-id"),
            (json.dumps(TEST_PROVIDER), "42"),
            (json.dumps(self.reviewer.identity_subject), '"  "'),
            ('["review"]', '["edit"]'),
            ('["review"]', '["review", "review"]'),
            ('["review"]', "[]"),
            (json.dumps(approval["validFrom"]), '"2026-12-03T08:00:00"'),
            (json.dumps(approval["validFrom"]), '"0"'),
            (json.dumps(approval["expiresAt"]), json.dumps(approval["validFrom"])),
        )
        for original, replacement in replacements:
            with self.subTest(field=original):
                self.assertIn(original, valid)
                self.write(valid.replace(original, replacement, 1))
                self.assert_unavailable(self.authority)
        self.write(json.dumps({"approvals": [approval, approval]}))
        self.assert_unavailable(self.authority)

    def test_two_current_qualifications_for_the_same_action_do_not_choose_arbitrarily(self) -> None:
        approval = self.approval()
        approval["qualifications"].append(self.entry(self.reviewer, uuid4(), "review"))
        approval["qualifications"].append(self.entry(self.reviewer, self.sign_ref, "sign"))
        self.write(json.dumps({"approvals": [approval]}))
        self.assertFalse(self.authority.available(self.reviewer, self.org_id, "review", self.now))
        self.assertTrue(self.authority.available(self.reviewer, self.org_id, "sign", self.now))

    def test_unreadable_or_untrusted_file_does_not_enable_actions(self) -> None:
        valid = json.dumps({"approvals": [self.approval()]})
        for mode in (0o000, 0o640 | stat.S_IWGRP, 0o644):
            with self.subTest(mode=oct(mode)):
                self.write(valid, mode)
                self.assert_unavailable(self.authority)
                self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), mode)
        self.write("{broken JSON")
        self.assert_unavailable(self.authority)
        target = self.path.with_suffix(".target")
        self.write(valid)
        self.path.replace(target)
        self.path.symlink_to(target)
        self.assert_unavailable(self.authority)
        self.path.unlink()
        self.path.mkdir()
        self.assert_unavailable(self.authority)
