from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

from shenban.product.collections.plans.catalog import CollectionPlanCatalog
from shenban.product.collections.plans.publisher import LocalCollectionPlanPublisher
from shenban.product.contents.catalog import ContentCatalog
from shenban.product.contents.models import AgeRange
from shenban.product.contents.package import Withdrawal
from shenban.product.contents.storage import object_root
from shenban.product.errors import ProductError
from tests.product.collection_plans.support import SyntheticPlanCase


class CollectionPlanSourceTests(SyntheticPlanCase):
    def setUp(self) -> None:
        super().setUp()
        self.publisher = LocalCollectionPlanPublisher(self.settings, self.clock)

    def test_rejects_content_until_published_and_accepts_only_matching_items_and_coverage(self) -> None:
        staged = self.material(publish=False)
        source = self.material()
        initial = self.material("phoneme", category="声母")
        manifest = self.plan(source.reference())
        invalid_plans = (
            self.plan(staged.reference()),
            self.plan(source.reference().model_copy(update={"item_id": uuid4()})),
            self.plan(source.reference().model_copy(update={"category": "sentence"})),
            self.plan(initial.reference()),
            manifest.model_copy(update={"locale": "en-US"}),
            manifest.model_copy(update={"age_range": AgeRange(min_years=6, max_years=10)}),
            manifest.model_copy(update={"data_origin": "real"}),
        )
        for invalid in invalid_plans:
            with self.subTest(plan=invalid):
                with self.assertRaises(ProductError):
                    self.publisher.publish(*self.files(invalid, self.approval(invalid)))
        self.assertEqual(self.catalog.available(self.session, "recognition", "synthetic", 7), ())
        self.assertEqual(self.catalog.available(self.session, "recognition", "real", 7), ())

        self.content.publish(staged.approval_path)
        approved = self.plan(staged.reference())
        published = self.publisher.publish(*self.files(approved, self.approval(approved)))
        self.assertEqual(self.catalog.available(self.session, "recognition", "synthetic", 7), (published,))

    def test_catalog_separates_plan_kind_age_origin_and_synthetic_mode(self) -> None:
        manifest = self.plan(self.material().reference(), kind="voice")
        paths = self.files(manifest, self.approval(manifest))
        voice = self.publisher.publish(*paths)
        identifier = voice.collection_plan_version_id
        self.assertEqual(self.catalog.available(self.session, "voice", "synthetic", 7), (voice,))
        self.assertEqual(self.catalog.available(self.session, "recognition", "synthetic", 7), ())
        self.assertEqual(self.catalog.available(self.session, "voice", "real", 7), ())
        self.assertEqual(self.catalog.available(self.session, "voice", "synthetic", 9), ())

        formal = replace(self.settings, allow_synthetic_data=False)
        restricted = CollectionPlanCatalog(formal, self.clock)
        self.assertEqual(restricted.available(self.session, "voice", "synthetic", 7), ())
        with self.assertRaises(ProductError) as unavailable:
            restricted.require(self.session, identifier, "voice", "synthetic", 7)
        self.assertEqual(unavailable.exception.status, 404)
        with self.assertRaises(ProductError) as disabled:
            LocalCollectionPlanPublisher(formal, self.clock).publish(*paths)
        self.assertEqual(disabled.exception.status, 403)

        external = replace(
            self.session,
            identity=self.session.identity.model_copy(update={"identity_provider": "synthetic-external-test"}),
        )
        self.assertEqual(self.catalog.available(external, "voice", "synthetic", 7), ())
        with self.assertRaises(ProductError) as wrong_kind:
            self.catalog.require(self.session, identifier, "recognition", "synthetic", 7)
        self.assertEqual(wrong_kind.exception.status, 404)

    def test_plan_review_and_underlying_content_licence_expire_at_their_own_deadline(self) -> None:
        deadline = self.now + timedelta(seconds=2)
        reviewed = self.plan(self.material().reference())
        self.publisher.publish(*self.files(reviewed, self.approval(reviewed, expires_at=deadline)))
        licensed = self.plan(self.material(expires_at=deadline).reference())
        self.publisher.publish(*self.files(licensed, self.approval(licensed)))
        self.now = deadline - timedelta(microseconds=1)
        self.assertEqual(len(self.catalog.available(self.session, "recognition", "synthetic", 7)), 2)

        self.now = deadline
        self.assertEqual(self.catalog.available(self.session, "recognition", "synthetic", 7), ())
        for manifest in (reviewed, licensed):
            with self.subTest(plan=manifest.collection_plan_version_id):
                with self.assertRaises(ProductError) as expired:
                    self.catalog.require(
                        self.session, manifest.collection_plan_version_id, "recognition", "synthetic", 7
                    )
                self.assertEqual(expired.exception.status, 410)

    def test_missing_demo_or_content_withdrawal_blocks_plan_and_audio(self) -> None:
        source = self.material()
        manifest = self.plan(source.reference())
        published = self.publisher.publish(*self.files(manifest, self.approval(manifest)))
        content = ContentCatalog(self.settings, self.clock)
        detail = content.detail(self.session, source.version_id)
        demo_id = published.items[0].audio_asset_id
        demo = next(asset for asset in detail.asset_refs if asset.asset_id == demo_id)
        object_path = object_root(self.settings) / demo.sha256
        missing_path = object_path.rename(self.root / "temporarily-unavailable-synthetic-demo.wav")

        self.assertEqual(self.catalog.available(self.session, "recognition", "synthetic", 7), ())
        with self.assertRaises(ProductError) as missing:
            self.catalog.require(self.session, published.collection_plan_version_id, "recognition", "synthetic", 7)
        self.assertEqual(missing.exception.status, 503)
        with self.assertRaises(ProductError) as unplayable:
            content.asset(self.session, source.version_id, demo_id)
        self.assertEqual(unplayable.exception.status, 503)

        missing_path.rename(object_path)
        self.assertEqual(self.catalog.available(self.session, "recognition", "synthetic", 7), (published,))
        self.content.withdraw(
            Withdrawal(version_id=source.version_id, withdrawn_by=self.reviewer, reason="合成内容许可撤回")
        )
        self.assertEqual(self.catalog.available(self.session, "recognition", "synthetic", 7), ())
        with self.assertRaises(ProductError) as removed:
            self.catalog.require(self.session, published.collection_plan_version_id, "recognition", "synthetic", 7)
        self.assertEqual(removed.exception.status, 410)
        with self.assertRaises(ProductError) as revoked:
            content.asset(self.session, source.version_id, demo_id)
        self.assertEqual(revoked.exception.status, 410)
