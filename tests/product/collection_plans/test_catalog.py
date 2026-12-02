import unittest
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from shenban.product.collections.plans.catalog import CollectionPlanCatalog
from shenban.product.collections.plans.publisher import LocalCollectionPlanPublisher
from shenban.product.database import ProductSettings, connect
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession, IdentityView, Role
from tests.product.collection_plans.support import SyntheticPlanCase


class CollectionPlanCatalogTests(unittest.TestCase):
    def test_empty_catalog_does_not_offer_a_plan_or_allow_a_guessed_version(self) -> None:
        with TemporaryDirectory() as directory:
            now = datetime(2026, 12, 2, tzinfo=UTC)
            settings = ProductSettings(database_path=Path(directory) / "state.sqlite3", allow_synthetic_data=True)
            session = ActiveSession(
                session_id="synthetic-plan-reader",
                expires_at=now,
                identity=IdentityView(
                    user_id=str(uuid4()),
                    identity_subject="synthetic-plan-reader",
                    display_name="合成计划测试读者",
                    roles=(Role.GUARDIAN,),
                ),
                token="synthetic-test-session",
            )
            catalog = CollectionPlanCatalog(settings, lambda: now)

            self.assertEqual(catalog.available(session, "recognition", "synthetic", 7), ())
            with self.assertRaises(ProductError) as unknown:
                catalog.require(session, uuid4(), "recognition", "synthetic", 7)
            self.assertEqual(unknown.exception.status, 404)


class CollectionPlanTransactionTests(SyntheticPlanCase):
    def test_catalog_reads_in_the_callers_transaction_and_leaves_it_open(self) -> None:
        source = self.material()
        manifest = self.plan(source.reference())
        publisher = LocalCollectionPlanPublisher(self.settings, self.clock)
        published = publisher.publish(*self.files(manifest, self.approval(manifest)))
        identifier = published.collection_plan_version_id
        with connect(self.settings) as connection:
            connection.execute("BEGIN EXCLUSIVE")
            self.assertEqual(
                self.catalog.available(self.session, "recognition", "synthetic", 7, connection=connection),
                (published,),
            )
            self.assertEqual(
                self.catalog.require(self.session, identifier, "recognition", "synthetic", 7, connection=connection),
                published,
            )
            self.assertIsNone(connection.row_factory)
            connection.execute(
                "INSERT INTO content_withdrawals (version_id,actor_id,reason,occurred_at) VALUES (?,?,?,?)",
                (str(source.version_id), str(self.reviewer), "同事务中的合成测试撤回", self.now.timestamp()),
            )
            self.assertEqual(
                self.catalog.available(self.session, "recognition", "synthetic", 7, connection=connection), ()
            )
            with self.assertRaises(ProductError) as expired:
                self.catalog.require(self.session, identifier, "recognition", "synthetic", 7, connection=connection)
            self.assertEqual(expired.exception.status, 410)
            self.assertIsNone(connection.row_factory)
            self.assertTrue(connection.in_transaction)
            connection.rollback()

        self.assertEqual(self.catalog.available(self.session, "recognition", "synthetic", 7), (published,))
