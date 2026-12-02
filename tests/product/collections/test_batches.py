from datetime import timedelta
from uuid import uuid4

from shenban.product.collections.models import CollectionDirectory, CollectionView, CreateCollection
from shenban.product.collections.plans.models import CollectionPlanManifest, CollectionPlanVersion
from shenban.product.collections.plans.publisher import LocalCollectionPlanPublisher
from shenban.product.responses import ApiReply
from tests.product.collection_plans.support import SyntheticPlanCase
from tests.product.collections.test_access import CollectionCase, child_path
from tests.product.support import ChildFixture


class CollectionBatchTests(SyntheticPlanCase, CollectionCase):
    def publish(self, value: CollectionPlanManifest) -> CollectionPlanVersion:
        return LocalCollectionPlanPublisher(self.settings, self.clock).publish(*self.files(value, self.approval(value)))

    def directory(self, owner: ChildFixture) -> CollectionDirectory:
        response = owner.client.get(child_path(owner.child.child_id) + "/collection-plans?kind=recognition")
        self.assertEqual(response.status_code, 200, response.text)
        return ApiReply[CollectionDirectory].model_validate_json(response.content).data

    def test_creation_resume_and_explicit_discard_use_the_reviewed_version(self) -> None:
        guardian = self.registered_child()
        child = ChildFixture(guardian.client, guardian.actor_id, guardian.csrf, self.sibling(guardian))
        consent = self.grant(child, "recognition_adaptation")
        item = self.material()
        manifest = self.plan(item.reference())
        plan = self.publish(manifest)
        self.assertEqual(self.directory(guardian).plans, ())
        context = self.directory(child)
        self.assertEqual(
            tuple(value.collection_plan_version_id for value in context.plans), (plan.collection_plan_version_id,)
        )
        self.assertEqual(context.plans[0].items[0].item_id, item.item.item_id)
        self.assertEqual(context.plans[0].items[0].audio_asset_id, item.item.audio_asset_id)
        self.assertEqual(str(context.consent_id), consent.consent_id)
        self.assertEqual(
            child.client.get(f"/api/v1/contents/{item.version_id}/assets/{item.item.audio_asset_id}").content,
            item.audio_path.read_bytes(),
        )
        assert context.consent_id is not None
        body = CreateCollection(
            kind="recognition",
            collection_plan_version_id=plan.collection_plan_version_id,
            consent_id=context.consent_id,
        )
        url = child_path(child.child.child_id) + "/collections"
        key = str(uuid4())
        payload = body.model_dump(mode="json", by_alias=True)
        first = child.client.post(url, json=payload, headers=child.headers(key))
        self.assertEqual(first.status_code, 201, first.text)
        created = ApiReply[CollectionView].model_validate_json(first.content)
        self.assertEqual(created.meta.operation_id, key)
        self.assertEqual(
            (created.data.confirmed_item_ids, created.data.status, created.data.revision), ((), "draft", 1)
        )
        for retry_key in (key, str(uuid4())):
            replay = child.client.post(url, json=payload, headers=child.headers(retry_key))
            self.assertEqual(ApiReply[CollectionView].model_validate_json(replay.content).data, created.data)

        later = self.publish(manifest.model_copy(update={"collection_plan_version_id": uuid4(), "version": 2}))
        self.assertEqual(
            tuple(value.collection_plan_version_id for value in self.directory(child).plans),
            (later.collection_plan_version_id, plan.collection_plan_version_id),
        )
        second = body.model_copy(update={"collection_plan_version_id": later.collection_plan_version_id})
        next_payload = second.model_dump(mode="json", by_alias=True)
        blocked = child.client.post(url, json=next_payload, headers=child.headers())
        self.assertEqual(blocked.status_code, 409, blocked.text)
        collection_url = f"/api/v1/collections/{created.data.collection_id}"
        stale = child.client.request("DELETE", collection_url, json={"expectedRevision": 2}, headers=child.headers())
        self.assertEqual(stale.status_code, 409, stale.text)
        discard_key = str(uuid4())
        for _ in range(2):
            cancelled = child.client.request(
                "DELETE", collection_url, json={"expectedRevision": 1}, headers=child.headers(discard_key)
            )
            self.assertEqual(cancelled.status_code, 200, cancelled.text)
            verified = ApiReply[CollectionView].model_validate_json(cancelled.content)
            self.assertEqual((verified.data.status, verified.data.revision), ("discarded", 2))

        self.now += timedelta(seconds=1)
        replaced = child.client.post(url, json=next_payload, headers=child.headers())
        self.assertEqual(replaced.status_code, 201, replaced.text)
        new = ApiReply[CollectionView].model_validate_json(replaced.content).data
        self.assertNotEqual(new.collection_id, created.data.collection_id)
        self.assertEqual(new.collection_plan_version_id, later.collection_plan_version_id)
        page = child.client.get(url, params={"kind": "recognition", "limit": 1})
        self.assertEqual(page.status_code, 200, page.text)
        first_page = ApiReply[tuple[CollectionView, ...]].model_validate_json(page.content)
        self.assertEqual(first_page.data, (new,))
        token = first_page.meta.next_cursor
        following = child.client.get(url, params={"kind": "recognition", "limit": 1, "cursor": token})
        self.assertEqual(following.status_code, 200, following.text)
        self.assertEqual(
            ApiReply[tuple[CollectionView, ...]].model_validate_json(following.content).data[0].status, "discarded"
        )

        gone = child.client.post(
            f"/api/v1/consents/{context.consent_id}/revoke",
            json={"expectedRevision": consent.revision, "reason": "测试撤回识别适配"},
            headers=child.headers(),
        )
        self.assertEqual(gone.status_code, 200, gone.text)
        self.assertEqual(child.client.get(url, params={"kind": "recognition"}).status_code, 403)
        self.assertIsNone(self.directory(child).consent_id)
        self.grant(child, "recognition_adaptation")
        latest = child.client.get(url, params={"kind": "recognition"})
        self.assertEqual(latest.status_code, 200, latest.text)
        self.assertEqual(ApiReply[tuple[CollectionView, ...]].model_validate_json(latest.content).data, ())
