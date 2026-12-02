from uuid import uuid4

from shenban.product.children.models import ConsentPurpose, ConsentView
from shenban.product.collections.models import CollectionDirectory, CollectionView
from shenban.product.consents.issuance.models import CreateConsent
from shenban.product.consents.issuance.service import issue_synthetic_consent_permission
from shenban.product.responses import ApiReply
from tests.product.child_workspace.support import WorkspaceCase
from tests.product.support import ChildFixture


def child_path(child_id: str) -> str:
    return f"/api/v1/children/{child_id}"


class CollectionCase(WorkspaceCase):
    def grant(self, owner: ChildFixture, purpose: ConsentPurpose) -> ConsentView:
        permission = issue_synthetic_consent_permission(
            self.settings, owner.actor_id, owner.child.child_id, purpose, clock=lambda: self.now
        )
        body = CreateConsent(
            purpose=permission.purpose,
            policy_version=permission.policy_version,
            evidence_ref=permission.evidence_ref,
            expires_at=permission.consent_expires_at,
        )
        issued = owner.client.post(
            child_path(owner.child.child_id) + "/consents",
            json=body.model_dump(mode="json", by_alias=True),
            headers=owner.headers(),
        )
        self.assertEqual(issued.status_code, 201, issued.text)
        return ApiReply[ConsentView].model_validate_json(issued.content).data


class CollectionAccessTests(CollectionCase):
    def test_active_consent_alone_cannot_create_an_unreviewed_plan(self) -> None:
        owner = self.registered_child()
        route = child_path(owner.child.child_id)
        directory, collections = route + "/collection-plans?kind=recognition", route + "/collections"
        public = self.enterContext(self.client())
        self.assertEqual(public.get(directory).status_code, 401)
        empty = owner.client.get(directory)
        self.assertEqual(empty.status_code, 200, empty.text)
        read = ApiReply[CollectionDirectory].model_validate_json(empty.content).data
        self.assertEqual(read.plans, ())
        self.assertIsNone(read.consent_id)
        self.assertEqual(owner.client.get(collections, params={"kind": "recognition"}).status_code, 403)
        wrong = self.grant(owner, "model_improvement")
        body = {"kind": "recognition", "collectionPlanVersionId": str(uuid4()), "consentId": wrong.consent_id}
        self.assertEqual(owner.client.post(collections, json=body, headers=owner.headers()).status_code, 403)
        matching = self.grant(owner, "recognition_adaptation")
        body["consentId"] = matching.consent_id
        result = owner.client.post(collections, json=body, headers=owner.headers())
        self.assertEqual(result.status_code, 404, result.text)
        direct = owner.client.get(collections, params={"kind": "recognition"})
        self.assertEqual(direct.status_code, 200, direct.text)
        self.assertEqual(ApiReply[tuple[CollectionView, ...]].model_validate_json(direct.content).data, ())
        self.assertEqual(owner.client.get(collections, params={"kind": "voice"}).status_code, 403)

    def test_child_mode_cannot_preview_sibling_or_reuse_its_optional_consent(self) -> None:
        owner = self.registered_child()
        sibling = self.sibling(owner)
        actor = ChildFixture(owner.client, owner.actor_id, owner.csrf, sibling)
        signed = self.grant(actor, "recognition_adaptation")
        device, guardian = self.other_device(owner.actor_id)
        response = self.activate(device, owner.child.child_id, guardian.meta.csrf_token)
        self.assertEqual(response.status_code, 200, response.text)
        sibling_path = child_path(sibling.child_id)
        mode = device.get(child_path(owner.child.child_id) + "/collection-plans?kind=recognition")
        self.assertEqual(mode.status_code, 200, mode.text)
        self.assertIsNone(ApiReply[CollectionDirectory].model_validate_json(mode.content).data.consent_id)
        self.assertEqual(device.get(sibling_path + "/collection-plans?kind=recognition").status_code, 403)
        self.assertEqual(device.get(sibling_path + "/collections").status_code, 403)
        own_plan = actor.client.get(sibling_path + "/collection-plans?kind=recognition")
        self.assertEqual(own_plan.status_code, 200, own_plan.text)
        found = ApiReply[CollectionDirectory].model_validate_json(own_plan.content).data
        self.assertEqual(str(found.consent_id), signed.consent_id)
