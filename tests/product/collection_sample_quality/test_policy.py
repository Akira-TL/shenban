import sqlite3
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from pydantic import ValidationError

from shenban.product.collections.plans.models import CollectionPlanVersion, EstimatedMinutes, PublishedPlanItem
from shenban.product.collections.sample_quality.models import (
    QualityPolicy,
    QualityPolicyApproval,
    QualityPolicyWithdrawal,
)
from shenban.product.collections.sample_quality.policy import QualityPolicyStore
from shenban.product.contents.models import AgeRange
from shenban.product.database import ProductSettings, connect
from shenban.product.errors import ProductError
from tests.product.collection_sample_quality.support import sample_policy


class QualityPolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.settings = ProductSettings(database_path=self.root / "state.sqlite3", allow_synthetic_data=True)
        self.now = datetime(2026, 12, 2, 8, tzinfo=UTC)
        self.store = QualityPolicyStore(self.settings, clock=lambda: self.now)
        self.policy = sample_policy()

    def approval(self, policy: QualityPolicy) -> QualityPolicyApproval:
        return QualityPolicyApproval(
            policy=policy,
            source_ref="合成质量政策审核凭据",
            review_ref=UUID(int=3),
            review_version="synthetic-review-1",
            reviewed_by=UUID(int=4),
            review_status="approved",
            reviewed_at=self.now - timedelta(minutes=1),
            expires_at=self.now + timedelta(days=1),
        )

    def documents(self, policy: QualityPolicy, approval: QualityPolicyApproval) -> tuple[Path, Path]:
        policy_file = self.root / "policy.json"
        approval_file = self.root / "approval.json"
        policy_file.write_text(policy.model_dump_json(by_alias=True), encoding="utf-8")
        approval_file.write_text(approval.model_dump_json(by_alias=True), encoding="utf-8")
        return policy_file, approval_file

    def plan(self) -> CollectionPlanVersion:
        return CollectionPlanVersion(
            collection_plan_id=UUID(int=5),
            collection_plan_version_id=UUID(int=6),
            version=1,
            data_origin="synthetic",
            kind="recognition",
            locale="zh-cn",
            age_range=AgeRange(min_years=6, max_years=8),
            title="合成测试跟读计划",
            estimated_minutes=EstimatedMinutes(min=1, max=2),
            items=(
                PublishedPlanItem(
                    item_id=UUID(int=7),
                    category="word",
                    content_version_id=UUID(int=8),
                    text="例词",
                    audio_asset_id=UUID(int=9),
                ),
            ),
            quality_policy_ref=self.policy.policy_ref,
            quality_policy_version=self.policy.version,
            device_notes="合成录音测试",
            created_by=self.policy.created_by,
            review_ref=UUID(int=10),
            review_version="synthetic-plan-1",
            reviewed_at=self.now - timedelta(minutes=1),
            published_at=self.now,
            expires_at=None,
        )

    def test_published_policy_is_read_inside_the_callers_transaction(self) -> None:
        paths = self.documents(self.policy, self.approval(self.policy))
        self.assertEqual(self.store.publish(*paths), self.policy)
        for path in paths:
            path.unlink()

        reopened = QualityPolicyStore(self.settings)
        with connect(self.settings) as connection:
            connection.execute("BEGIN EXCLUSIVE")
            connection.row_factory = sqlite3.Row
            self.assertEqual(reopened.require(connection, self.plan(), self.now), self.policy)
            self.assertTrue(connection.in_transaction)
            self.assertIs(connection.row_factory, sqlite3.Row)
            connection.rollback()

    def test_absent_policy_fails_closed_in_an_uninitialized_database(self) -> None:
        with connect(self.settings) as connection, self.assertRaises(ProductError) as error:
            self.store.require(connection, self.plan(), self.now)
        self.assertEqual((error.exception.status, error.exception.code), (503, "QUALITY_POLICY_UNAVAILABLE"))

    def test_plan_must_match_the_approved_scope_and_exact_version(self) -> None:
        self.store.publish(*self.documents(self.policy, self.approval(self.policy)))
        plan = self.plan()
        with connect(self.settings) as connection:
            for change in (
                {"quality_policy_ref": UUID(int=11)},
                {"quality_policy_version": "unregistered-version"},
                {"kind": "voice"},
                {"data_origin": "real"},
                {"locale": "zh-TW"},
            ):
                with self.subTest(change=change):
                    with self.assertRaises(ProductError) as error:
                        self.store.require(connection, plan.model_copy(update=change), self.now)
                    self.assertEqual(
                        (error.exception.status, error.exception.code), (503, "QUALITY_POLICY_UNAVAILABLE")
                    )

    def test_only_an_independent_review_with_source_and_the_exact_policy_can_be_published(self) -> None:
        review = self.approval(self.policy)
        for untrusted in (
            review.model_copy(update={"reviewed_by": self.policy.created_by}),
            review.model_copy(update={"source_ref": " "}),
        ):
            with self.assertRaises(ValidationError):
                self.store.publish(*self.documents(self.policy, untrusted))

        altered = self.policy.model_copy(update={"min_duration_ms": 300})
        with self.assertRaises(ProductError) as error:
            self.store.publish(*self.documents(altered, review))
        self.assertEqual((error.exception.status, error.exception.code), (409, "STATE_TRANSITION_INVALID"))

        with connect(self.settings) as connection, self.assertRaises(ProductError) as missing:
            self.store.require(connection, self.plan(), self.now)
        self.assertEqual(missing.exception.code, "QUALITY_POLICY_UNAVAILABLE")

    def test_no_expired_future_or_incompatible_review_can_be_published(self) -> None:
        review = self.approval(self.policy)
        expired = review.model_copy(update={"expires_at": self.now})
        with self.assertRaises(ProductError) as error:
            self.store.publish(*self.documents(self.policy, expired))
        self.assertEqual((error.exception.status, error.exception.code), (410, "QUALITY_POLICY_EXPIRED"))

        future = review.model_copy(update={"reviewed_at": self.now + timedelta(minutes=1)})
        with self.assertRaises(ProductError) as error:
            self.store.publish(*self.documents(self.policy, future))
        self.assertEqual(error.exception.code, "QUALITY_POLICY_UNAVAILABLE")

        wrong_rate = self.policy.model_copy(update={"sample_rate": 8000})
        with self.assertRaises(ProductError) as error:
            self.store.publish(*self.documents(wrong_rate, self.approval(wrong_rate)))
        self.assertEqual((error.exception.status, error.exception.code), (422, "VALIDATION_FAILED"))

    def test_synthetic_policies_require_the_configured_permission_to_publish_and_read(self) -> None:
        disabled = QualityPolicyStore(
            ProductSettings(database_path=self.settings.database_path), clock=lambda: self.now
        )
        paths = self.documents(self.policy, self.approval(self.policy))
        with self.assertRaises(ProductError) as error:
            disabled.publish(*paths)
        self.assertEqual((error.exception.status, error.exception.code), (403, "GRANT_DENIED"))

        self.store.publish(*paths)
        with connect(self.settings) as connection, self.assertRaises(ProductError) as error:
            disabled.require(connection, self.plan(), self.now)
        self.assertEqual((error.exception.status, error.exception.code), (403, "GRANT_DENIED"))

    def test_withdrawal_and_expiry_prevent_reuse_but_preserve_the_review(self) -> None:
        approval = self.approval(self.policy)
        paths = self.documents(self.policy, approval)
        self.store.publish(*paths)
        with connect(self.settings) as connection, self.assertRaises(ProductError) as expired:
            self.store.require(connection, self.plan(), approval.expires_at)
        self.assertEqual((expired.exception.status, expired.exception.code), (410, "QUALITY_POLICY_EXPIRED"))

        withdrawal = QualityPolicyWithdrawal(
            policy_ref=self.policy.policy_ref,
            version=self.policy.version,
            withdrawn_by=approval.reviewed_by,
            reason="撤回合成测试政策",
        )
        receipt = self.store.withdraw(withdrawal)
        self.assertEqual(receipt.withdrawn_at, self.now)
        self.assertEqual(self.store.withdraw(withdrawal), receipt)
        with connect(self.settings) as connection, self.assertRaises(ProductError) as revoked:
            self.store.require(connection, self.plan(), self.now)
        self.assertEqual((revoked.exception.status, revoked.exception.code), (410, "QUALITY_POLICY_WITHDRAWN"))

        with self.assertRaises(ProductError) as error:
            self.store.publish(*paths)
        self.assertEqual(error.exception.code, "STATE_TRANSITION_INVALID")
        saved = self.store.approval_document(self.policy.policy_ref, self.policy.version)
        self.assertEqual(QualityPolicyApproval.model_validate_json(saved), approval)

    def test_published_policy_and_review_cannot_be_replaced(self) -> None:
        approval = self.approval(self.policy)
        paths = self.documents(self.policy, approval)
        self.assertEqual(self.store.publish(*paths), self.store.publish(*paths))
        changed_policy = self.policy.model_copy(update={"max_noise_floor_dbfs": -35})
        changed_review = approval.model_copy(update={"review_version": "different-review"})
        for policy, review in ((changed_policy, self.approval(changed_policy)), (self.policy, changed_review)):
            with self.assertRaises(ProductError) as error:
                self.store.publish(*self.documents(policy, review))
            self.assertEqual(error.exception.code, "STATE_TRANSITION_INVALID")

        with connect(self.settings) as connection:
            for statement in (
                "UPDATE collection_quality_policy_versions SET manifest='{}'",
                "DELETE FROM collection_quality_policy_versions",
                "INSERT OR REPLACE INTO collection_quality_policy_versions "
                "SELECT * FROM collection_quality_policy_versions",
            ):
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute(statement)
            self.assertEqual(self.store.require(connection, self.plan(), self.now), self.policy)
