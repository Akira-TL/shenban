from uuid import UUID, uuid4

from shenban.product.collections.models import CollectionView, CreateCollection
from shenban.product.collections.plans.models import CollectionPlanManifest, CollectionPlanVersion
from shenban.product.collections.plans.publisher import LocalCollectionPlanPublisher
from shenban.product.responses import ApiReply
from tests.product.collection_plans.support import SyntheticPlanCase
from tests.product.collections.test_access import CollectionCase
from tests.product.support import ChildFixture


class CaptureCase(SyntheticPlanCase, CollectionCase):
    def approved_collection(self, item_count: int = 1) -> tuple[ChildFixture, CollectionPlanManifest, CollectionView]:
        guardian = self.registered_child()
        child = ChildFixture(guardian.client, guardian.actor_id, guardian.csrf, self.sibling(guardian))
        consent = self.grant(child, "recognition_adaptation")
        manifest = self.plan(*(self.material().reference() for _ in range(item_count)))
        plan = LocalCollectionPlanPublisher(self.settings, self.clock).publish(
            *self.files(manifest, self.approval(manifest))
        )
        self.assertIsInstance(plan, CollectionPlanVersion)
        body = CreateCollection(
            kind="recognition",
            collection_plan_version_id=plan.collection_plan_version_id,
            consent_id=UUID(consent.consent_id),
        )
        response = child.client.post(
            f"/api/v1/children/{child.child.child_id}/collections",
            json=body.model_dump(by_alias=True, mode="json"),
            headers=child.headers(),
        )
        self.assertEqual(response.status_code, 201, response.text)
        return child, manifest, ApiReply[CollectionView].model_validate_json(response.content).data


class CaptureGateTests(CaptureCase):
    def test_published_plan_without_quality_approval_cannot_start_sample_processing(self) -> None:
        child, manifest, collection = self.approved_collection()
        path = f"/api/v1/collections/{collection.collection_id}"
        capture = child.client.get(path + "/capture")
        self.assertEqual(capture.status_code, 200, capture.text)
        data = capture.json()["data"]
        self.assertEqual(data["plan"]["collectionPlanVersionId"], str(manifest.collection_plan_version_id))
        self.assertEqual(data["samples"], [])
        self.assertFalse(data["recordingAvailable"])
        self.assertIn("尚未登记", data["unavailableReason"])

        response = child.client.post(
            path + "/samples",
            json={"itemId": str(manifest.items[0].item_id), "attemptId": str(uuid4()), "recordingId": str(uuid4())},
            headers=child.headers(),
        )
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(response.json()["error"]["code"], "QUALITY_POLICY_UNAVAILABLE")
        self.assertEqual(child.client.get(path + "/capture").json()["data"]["samples"], [])
