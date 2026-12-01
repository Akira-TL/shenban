from shenban.product.database import connect
from tests.product.scenes.support import SceneTestCase


class SceneTransactionTests(SceneTestCase):
    def test_receipt_storage_failure_rolls_back_scene_mutation_and_does_not_consume_key(self) -> None:
        owner = self.registered_child()
        scene = self.create_scene(owner)
        headers = owner.headers()
        body = {"name": "应当完整保存", "expectedRevision": 1}
        with connect(self.settings) as connection:
            connection.executescript(
                "CREATE TRIGGER scene_test_receipt_failure BEFORE INSERT ON product_scene_operations "
                "WHEN json_extract(NEW.receipt_json, '$.action') = 'update' BEGIN "
                "SELECT RAISE(ABORT, 'controlled receipt storage failure'); END;"
            )
        response = owner.client.patch(self.target(scene.scene_id), json=body, headers=headers)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(self.custom_scenes(owner), (scene,))
        with connect(self.settings) as connection:
            connection.execute("DROP TRIGGER scene_test_receipt_failure")
        retry = owner.client.patch(self.target(scene.scene_id), json=body, headers=headers)
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(retry.json()["data"]["revision"], 2)
        self.assertEqual(self.custom_scenes(owner)[0].name, "应当完整保存")
