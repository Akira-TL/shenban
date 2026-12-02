import os
from unittest.mock import patch

from tests.product.collection_samples.test_capture import CaptureCase


class AdaptationReadinessTests(CaptureCase):
    def test_an_unapproved_collection_cannot_start_a_training_job(self) -> None:
        with patch.dict(os.environ, {"SHENBAN_PERSONAL_ADAPTATION_POLICIES": ""}):
            child, _, collection = self.approved_collection()
            path = f"/api/v1/collections/{collection.collection_id}/build"
            ready = child.client.get(path)
            self.assertEqual(ready.status_code, 200, ready.text)
            self.assertEqual(ready.json()["data"]["errorCode"], "ADAPTATION_POLICY_UNAVAILABLE")
            self.assertIs(ready.json()["data"]["available"], False)
            self.assertIsNone(ready.json()["data"]["minimumTrainingSamples"])
            params = {
                "purpose": "recognition_adaptation",
                "consentId": str(collection.consent_id),
                "expectedRevision": collection.revision,
            }
            started = child.client.post(path, json=params, headers=child.headers())
            self.assertEqual(started.status_code, 503, started.text)
            self.assertEqual(started.json()["error"]["code"], "ADAPTATION_POLICY_UNAVAILABLE")
            self.assertIsNone(child.client.get(path).json()["data"]["latestJob"])
