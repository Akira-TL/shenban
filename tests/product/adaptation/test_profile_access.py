from tests.product.collection_samples.test_capture import CaptureCase


class ProfileAccessTests(CaptureCase):
    def test_a_collection_without_a_verified_candidate_has_no_profile_to_activate(self) -> None:
        owner, _, _ = self.approved_collection()
        child = owner.child.child_id
        path = f"/api/v1/children/{child}/recognition-profile"
        visible = owner.client.get(path)
        self.assertEqual(visible.status_code, 200, visible.text)
        self.assertIsNone(visible.json()["data"])
        body = {"active": True, "expectedRevision": 1}
        denied = owner.client.patch(path, json=body, headers=owner.headers())
        self.assertEqual(denied.status_code, 404, denied.text)
        stranger = self.registered_child()
        self.assertIn(stranger.client.get(path).status_code, (403, 404))
        self.assertIn(stranger.client.patch(path, json=body, headers=stranger.headers()).status_code, (403, 404))
