from uuid import uuid4

from shenban.product.child_workspace.routes import ChildWorkspaceReply
from shenban.product.database import connect
from shenban.product.identity import provision_identity
from shenban.product.identity.models import IdentityResponse, Role
from shenban.product.responses import ApiReply
from shenban.product.scenes.models import SceneView
from tests.product.child_workspace.support import PATH, WorkspaceCase


class ChildConsumerTests(WorkspaceCase):
    def test_scenes_and_reading_use_the_same_bound_child_after_cookie_replacement(self) -> None:
        owner = self.owner()
        child_id = owner.child.child_id
        sibling_id = self.sibling(owner).child_id
        self.child_mode(owner)
        child = ChildWorkspaceReply.model_validate_json(owner.client.get(PATH).content)
        child_path = f"/api/v1/children/{child_id}"
        other_path = f"/api/v1/children/{sibling_id}"
        headers = {"X-CSRF-Token": child.meta.csrf_token, "Idempotency-Key": str(uuid4())}
        body = {"name": "合成场景", "phrases": ["合成测试短语"]}
        created = owner.client.post(child_path + "/scenes", headers=headers, json=body)
        self.assertEqual(created.status_code, 201)
        scene = ApiReply[SceneView].model_validate_json(created.content).data
        self.assertEqual(str(scene.created_by), self.activity(owner.client, child_id).actor_id)
        self.assertEqual(str(scene.child_id), child_id)
        self.assertEqual(owner.client.get(child_path + "/scenes").status_code, 200)
        shelf = owner.client.get(child_path + "/bookshelf")
        self.assertEqual(shelf.status_code, 200)
        self.assertEqual(shelf.json()["data"], [])
        self.assertEqual(owner.client.get(other_path + "/bookshelf").status_code, 403)
        self.assertEqual(owner.client.get(other_path + "/scenes").status_code, 403)
        self.assertEqual(owner.client.post(other_path + "/scenes", headers=headers, json=body).status_code, 403)
        with self.client() as public:
            system = public.get("/api/v1/scenes/system", params={"childId": child_id})
            self.assertNotIn(scene.name, system.text)
            for suffix in ("scenes", "bookshelf"):
                self.assertEqual(public.get(child_path + "/" + suffix).status_code, 401)

    def test_co_guardian_cannot_activate_and_primary_binding_does_not_cross_families(self) -> None:
        owner = self.owner()
        outsider = self.owner()
        self.assertEqual(self.activate(outsider.client, owner.child.child_id, outsider.csrf).status_code, 404)
        co = provision_identity(self.settings, "合成共同监护人", (Role.GUARDIAN,), clock=lambda: self.now)
        with connect(self.settings) as conn:
            conn.execute(
                "INSERT INTO guardian_children (relationship_id,guardian_id,child_id,role,status,verification_ref,"
                "verified_at,revision,created_at,updated_at,created_by) VALUES (?,?,?,'co_guardian','verified',?,"
                "?,1,?,?,?)",
                (
                    str(uuid4()),
                    co.user_id,
                    owner.child.child_id,
                    str(uuid4()),
                    self.now.timestamp(),
                    self.now.timestamp(),
                    self.now.timestamp(),
                    owner.actor_id,
                ),
            )
        with self.client() as device:
            login = device.post("/api/v1/session/login", json={"credential": co.credential})
            self.assertEqual(login.status_code, 200)
            meta = IdentityResponse.model_validate_json(login.content).meta
            self.assertEqual(self.activate(device, owner.child.child_id, meta.csrf_token).status_code, 404)
