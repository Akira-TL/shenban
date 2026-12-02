import sqlite3
from datetime import timedelta
from uuid import uuid4

from pydantic import ValidationError

from shenban.product.collections.plans.catalog import CollectionPlanCatalog
from shenban.product.collections.plans.models import CollectionPlanApproval, PlanWithdrawal
from shenban.product.collections.plans.publisher import LocalCollectionPlanPublisher
from shenban.product.contents.catalog import ContentCatalog
from shenban.product.database import connect
from shenban.product.errors import ProductError
from tests.product.collection_plans.support import SyntheticPlanCase


class CollectionPlanPublicationTests(SyntheticPlanCase):
    def test_frozen_plan_reuses_published_synthetic_items_and_demonstrations_after_reopen(self) -> None:
        sources = (self.material("phoneme"), self.material("word"), self.material("sentence"))
        manifest = self.plan(*(source.reference() for source in sources))
        approval = self.approval(manifest)
        publisher = LocalCollectionPlanPublisher(self.settings, self.clock)
        paths = self.files(manifest, approval)
        published = publisher.publish(*paths)
        for path in paths:
            path.unlink()
        for source in sources:
            source.audio_path.unlink()

        saved = CollectionPlanApproval.model_validate_json(
            publisher.approval_document(manifest.collection_plan_version_id)
        )
        self.assertEqual(saved, approval)
        reopened = CollectionPlanCatalog(self.settings, self.clock)
        self.assertEqual(reopened.available(self.session, "recognition", "synthetic", 7), (published,))
        pinned = reopened.require(self.session, manifest.collection_plan_version_id, "recognition", "synthetic", 8)
        self.assertEqual(pinned.published_at, self.now)
        self.assertEqual((pinned.estimated_minutes.min, pinned.estimated_minutes.max), (3, 6))
        self.assertEqual((pinned.review_ref, pinned.review_version), (approval.review_ref, approval.review_version))
        self.assertEqual(pinned.quality_policy_ref, manifest.quality_policy_ref)
        self.assertEqual(tuple(item.category for item in pinned.items), ("syllable", "word", "sentence"))
        content = ContentCatalog(self.settings, self.clock)
        for item, source in zip(pinned.items, sources, strict=True):
            self.assertEqual(item.content_version_id, source.version_id)
            self.assertEqual(item.item_id, source.item.item_id)
            self.assertEqual(item.text, "合成测试题目")
            self.assertEqual(item.audio_asset_id, source.item.audio_asset_id)
            mime, demo = content.asset(self.session, item.content_version_id, item.audio_asset_id)
            self.assertEqual(mime, "audio/wav")
            self.assertTrue(demo.startswith(b"RIFF"))

    def test_withdrawn_plan_stays_frozen_and_cannot_be_opened_or_republished(self) -> None:
        manifest = self.plan(self.material().reference())
        approval = self.approval(manifest)
        publisher = LocalCollectionPlanPublisher(self.settings, self.clock)
        paths = self.files(manifest, approval)
        publisher.publish(*paths)
        withdrawal = PlanWithdrawal(
            collection_plan_version_id=manifest.collection_plan_version_id,
            withdrawn_by=self.reviewer,
            reason="合成测试下架原因",
        )

        receipt = publisher.withdraw(withdrawal)
        self.assertEqual(receipt.withdrawn_at, self.now)
        self.assertEqual(publisher.withdraw(withdrawal), receipt)
        self.assertEqual(self.catalog.available(self.session, "recognition", "synthetic", 7), ())
        with self.assertRaises(ProductError) as expired:
            self.catalog.require(self.session, manifest.collection_plan_version_id, "recognition", "synthetic", 7)
        self.assertEqual(expired.exception.status, 410)
        with self.assertRaises(ProductError) as conflict:
            publisher.publish(*paths)
        self.assertEqual(conflict.exception.status, 409)
        self.assertEqual(
            CollectionPlanApproval.model_validate_json(
                publisher.approval_document(manifest.collection_plan_version_id)
            ),
            approval,
        )

    def test_publication_requires_an_independent_current_document_for_the_exact_plan(self) -> None:
        manifest = self.plan(self.material().reference())
        approval = self.approval(manifest)
        publisher = LocalCollectionPlanPublisher(self.settings, self.clock)
        manifest_path, approval_path = self.files(manifest, approval)
        approval_path.unlink()
        with self.assertRaises(FileNotFoundError):
            publisher.publish(manifest_path, approval_path)
        approval_path.write_text("合成无效文书", encoding="utf-8")
        with self.assertRaises(ValidationError):
            publisher.publish(manifest_path, approval_path)

        for invalid in (
            approval.model_copy(update={"reviewed_by": manifest.created_by}),
            approval.model_copy(update={"review_status": "pending"}),
            approval.model_copy(update={"reviewed_at": self.now + timedelta(seconds=1)}),
        ):
            with self.subTest(review=invalid):
                with self.assertRaises(ValueError):
                    publisher.publish(*self.files(manifest, invalid))
                self.assertEqual(self.catalog.available(self.session, "recognition", "synthetic", 7), ())

        edited = manifest.model_copy(update={"quality_policy_ref": uuid4()})
        with self.assertRaises(ProductError) as conflict:
            publisher.publish(*self.files(edited, approval))
        self.assertEqual(conflict.exception.status, 409)
        self.assertEqual(self.catalog.available(self.session, "recognition", "synthetic", 7), ())

        paths = self.files(manifest, approval)
        published = publisher.publish(*paths)
        self.now += timedelta(seconds=1)
        self.assertEqual(publisher.publish(*paths), published)

    def test_new_head_keeps_the_earlier_version_pinned_but_never_falls_back_to_it(self) -> None:
        manifest = self.plan(self.material().reference())
        publisher = LocalCollectionPlanPublisher(self.settings, self.clock)
        old = publisher.publish(*self.files(manifest, self.approval(manifest)))
        second = manifest.model_copy(
            update={"collection_plan_version_id": uuid4(), "version": 2, "title": "合成计划版本二"}
        )
        current = publisher.publish(*self.files(second, self.approval(second)))

        self.assertEqual(self.catalog.available(self.session, "recognition", "synthetic", 7), (current,))
        self.assertEqual(
            self.catalog.require(self.session, old.collection_plan_version_id, "recognition", "synthetic", 7), old
        )

        for contender in (
            manifest.model_copy(update={"title": "尝试原地改写"}),
            second.model_copy(update={"collection_plan_version_id": uuid4()}),
            second.model_copy(update={"collection_plan_version_id": uuid4(), "version": 3, "kind": "voice"}),
        ):
            with self.subTest(plan=contender):
                with self.assertRaises(ProductError) as change:
                    publisher.publish(*self.files(contender, self.approval(contender)))
                self.assertEqual(change.exception.status, 409)

        publisher.withdraw(
            PlanWithdrawal(
                collection_plan_version_id=second.collection_plan_version_id,
                withdrawn_by=self.reviewer,
                reason="合成下架新版本",
            )
        )
        self.assertEqual(self.catalog.available(self.session, "recognition", "synthetic", 7), ())
        self.assertEqual(
            self.catalog.require(self.session, old.collection_plan_version_id, "recognition", "synthetic", 7), old
        )

    def test_frozen_database_row_cannot_change_and_recovered_mismatched_document_is_rejected(self) -> None:
        manifest = self.plan(self.material().reference())
        approval = self.approval(manifest)
        publisher = LocalCollectionPlanPublisher(self.settings, self.clock)
        publisher.publish(*self.files(manifest, approval))
        changed = manifest.model_copy(update={"title": "合成的非原审核内容"})
        incorrect_evidence = approval.model_copy(update={"plan": changed}).model_dump_json(by_alias=True).encode()

        with connect(self.settings) as connection:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("UPDATE collection_plan_versions SET approval_document=?", (incorrect_evidence,))
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    "INSERT OR REPLACE INTO collection_plan_versions SELECT * FROM collection_plan_versions"
                )
            connection.execute("DROP TRIGGER collection_plan_versions_no_UPDATE")
            connection.execute("UPDATE collection_plan_versions SET approval_document=?", (incorrect_evidence,))

        self.assertEqual(self.catalog.available(self.session, "recognition", "synthetic", 7), ())
        with self.assertRaises(ProductError) as invalid:
            self.catalog.require(self.session, manifest.collection_plan_version_id, "recognition", "synthetic", 7)
        self.assertEqual(invalid.exception.status, 503)
