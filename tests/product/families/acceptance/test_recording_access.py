from datetime import timedelta
from uuid import UUID, uuid4

from shenban.product.recordings.models import SyntheticRecordingInput
from shenban.product.recordings.stage import stage_synthetic_recording
from tests.product.recordings.support import RecordingCase

from .support import AcceptanceCase


class FamilyRecordingAccessTests(AcceptanceCase):
    def test_accepting_child_profile_access_does_not_grant_access_to_existing_audio(self) -> None:
        self.acceptance_network.actions = ("child.read",)
        audio = self.root / "family-tone.wav"
        RecordingCase.write_wave(audio, duration_ms=300)
        stored = stage_synthetic_recording(
            self.settings,
            SyntheticRecordingInput(
                input_path=audio,
                child_id=UUID(self.owner.child.child_id),
                actor_id=UUID(self.owner.actor_id),
                purpose="service",
                retention_until=self.now + timedelta(hours=1),
                operation_id=uuid4(),
            ),
            clock=self.clock,
        )
        media = f"/api/v1/recordings/{stored.recording_id}/media?purpose=service"
        original = self.family.get(media, headers={"Range": "bytes=0-43"})
        self.assertEqual(original.status_code, 206)
        self.assertEqual(original.content[:4], b"RIFF")
        invitation = self.invited()
        receipt = self.accepted(invitation.invitation_id, self.acceptance_body(invitation)).data
        self.assertEqual(receipt.scopes, ("child.read",))
        self.assertEqual(self.recipient.get(f"/api/v1/children/{self.owner.child.child_id}").status_code, 200)
        metadata = self.recipient.get(f"/api/v1/recordings/{stored.recording_id}")
        response = self.recipient.get(media, headers={"Range": "bytes=0-43"})
        self.assertIn(metadata.status_code, (403, 404))
        self.assertIn(response.status_code, (403, 404))
        self.assertEqual(response.headers["content-type"], "application/json")
