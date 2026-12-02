import os
import subprocess
import sys
from datetime import UTC, datetime

from shenban.product.collections.plans.models import (
    CollectionPlanApproval,
    CollectionPlanVersion,
    PlanWithdrawalReceipt,
)
from tests.product.collection_plans.support import SyntheticPlanCase


class CollectionPlanCliTests(SyntheticPlanCase):
    def cli(self, *arguments: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            (sys.executable, "-m", "shenban.product.collections.plans", *arguments),
            env={
                **os.environ,
                "SHENBAN_PRODUCT_DATABASE": str(self.settings.database_path),
                "SHENBAN_ALLOW_SYNTHETIC_DATA": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
            },
            capture_output=True,
            check=True,
            timeout=30,
        )

    def test_local_cli_persists_a_synthetic_publication_approval_and_withdrawal(self) -> None:
        self.now = datetime.now(UTC)
        source = self.material()
        manifest = self.plan(source.reference())
        approval = self.approval(manifest)
        paths = self.files(manifest, approval)
        self.assertIn(b'"estimatedMinutes"', self.cli("schema", "plan").stdout)
        self.assertIn(b'"reviewedBy"', self.cli("schema", "approval").stdout)

        published = self.cli("publish", *(str(path) for path in paths))
        snapshot = CollectionPlanVersion.model_validate_json(published.stdout)
        identifier = str(snapshot.collection_plan_version_id)
        self.assertEqual(snapshot.collection_plan_version_id, manifest.collection_plan_version_id)
        self.assertEqual(snapshot.data_origin, "synthetic")
        self.now = datetime.now(UTC)
        self.assertEqual(self.catalog.available(self.session, "recognition", "synthetic", 7), (snapshot,))

        for path in paths:
            path.unlink()
        receipt = self.cli("withdraw", identifier, "--by", str(self.reviewer), "--reason", "合成命令行下架")
        withdrawn = PlanWithdrawalReceipt.model_validate_json(receipt.stdout)
        self.assertEqual(withdrawn.collection_plan_version_id, snapshot.collection_plan_version_id)
        self.assertEqual(self.catalog.available(self.session, "recognition", "synthetic", 7), ())
        self.assertEqual(CollectionPlanApproval.model_validate_json(self.cli("evidence", identifier).stdout), approval)
