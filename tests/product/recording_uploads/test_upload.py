import hashlib
import io
import wave
from unittest.mock import patch

from tests.product.child_workspace.support import WorkspaceCase


def waveform(milliseconds: int = 100) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as writer:
        writer.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        cycle = (1200).to_bytes(2, "little", signed=True) * 20 + (-1200).to_bytes(2, "little", signed=True) * 20
        writer.writeframes((cycle * (milliseconds * 16 // 40 + 1))[: milliseconds * 32])
    return output.getvalue()


class RecordingUploadTests(WorkspaceCase):
    def test_reserve_only_returns_a_same_origin_object_and_does_not_create_a_recording(self) -> None:
        with patch.dict(
            "os.environ",
            {
                "SHENBAN_RECORDING_TEST_RETENTION_SECONDS": "900",
                "SHENBAN_RECORDING_CLAMD_SOCKET": "/run/clamav/clamd.ctl",
            },
        ):
            owner = self.owner()
            consents = owner.client.get(f"/api/v1/children/{owner.child.child_id}/consents")
            self.assertEqual(consents.status_code, 200)
            consent_id = next(item["consentId"] for item in consents.json()["data"] if item["purpose"] == "service")
            payload = waveform()
            response = owner.client.post(
                "/api/v1/recordings/uploads",
                headers=owner.headers(),
                json={
                    "childId": owner.child.child_id,
                    "purpose": "service",
                    "consentId": consent_id,
                    "mime": "audio/wav",
                    "byteSize": len(payload),
                    "expectedDurationMs": 100,
                    "sha256": hashlib.sha256(payload).hexdigest(),
                },
            )
            self.assertEqual(response.status_code, 201, response.text)
            data = response.json()["data"]
            self.assertEqual(data["uploadUrl"], f"/api/v1/recordings/uploads/{data['uploadId']}/content")
            self.assertNotIn("recordingId", data)
