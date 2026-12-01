from datetime import timedelta
from uuid import UUID, uuid4

from shenban.product.recordings.models import SyntheticRecordingInput

from .support import MemberActions, OrganizationRecordingCase


class RecordingGrantTests(OrganizationRecordingCase):
    def test_real_configure_activate_reduce_and_revoke_control_new_streams(self) -> None:
        recording = self.stage()
        headers = {"X-Organization-ID": self.org_id}
        client = self.therapist.client
        self.assertEqual(client.get(recording.media_path, headers=headers).status_code, 403)
        self.save_grant(0, "configured")
        self.assertEqual(client.get(recording.media_path, headers=headers).status_code, 403)
        active = self.save_grant(1, "active")
        self.assertEqual(client.get(recording.media_path, headers=headers).status_code, 200)
        self.assertEqual(client.get(recording.media_path).status_code, 403)
        self.assertEqual(self.admin_client.get(recording.media_path, headers=headers).status_code, 403)
        reduced = self.save_grant(active.revision, "configured", scopes=("report.read",))
        self.assertEqual(client.get(recording.media_path, headers=headers).status_code, 403)
        self.save_grant(reduced.revision, "configured")
        restored = self.save_grant(reduced.revision + 1, "active")
        self.assertEqual(client.get(recording.media_path, headers=headers).status_code, 200)
        self.save_grant(restored.revision, "revoked")
        self.assertEqual(client.get(recording.media_path, headers=headers).status_code, 403)
        self.assertEqual(self.owner.client.get(recording.media_path).status_code, 200)

    def test_member_action_root_expiry_and_suspension_are_checked_each_request(self) -> None:
        recording = self.stage()
        self.activate_grant()
        headers = {"X-Organization-ID": self.org_id}
        member = self.therapist.member
        changed = self.admin_client.patch(
            f"/api/v1/ops/members/{member.membership_id}",
            json=MemberActions(expectedRevision=member.revision, actions=["report.read"]),
            headers=self.admin_headers(),
        )
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(self.therapist.client.get(recording.media_path, headers=headers).status_code, 403)
        restored = self.admin_client.patch(
            f"/api/v1/ops/members/{member.membership_id}",
            json=MemberActions(expectedRevision=member.revision + 1, actions=["audio.read"], resourceIds=[]),
            headers=self.admin_headers(),
        )
        self.assertEqual(restored.status_code, 200)
        self.assertEqual(self.therapist.client.get(recording.media_path, headers=headers).status_code, 403)
        stopped = self.admin_client.patch(
            f"/api/v1/ops/members/{member.membership_id}",
            json=MemberActions(expectedRevision=member.revision + 2, status="suspended"),
            headers=self.admin_headers(),
        )
        self.assertEqual(stopped.status_code, 200)
        self.assertEqual(self.therapist.client.get(recording.media_path, headers=headers).status_code, 401)

    def test_grant_expiry_and_other_child_do_not_inherit_media_access(self) -> None:
        recording = self.stage()
        expires = self.now + timedelta(seconds=10)
        self.save_grant(0, "configured", expires_at=expires)
        self.save_grant(1, "active", expires_at=expires)
        headers = {"X-Organization-ID": self.org_id}
        self.assertEqual(self.therapist.client.get(recording.media_path, headers=headers).status_code, 200)
        other = self.registered_child()
        request = SyntheticRecordingInput(
            input_path=self.input_path,
            actor_id=UUID(other.actor_id),
            child_id=UUID(other.child.child_id),
            purpose="service",
            retention_until=self.now + timedelta(hours=1),
            operation_id=uuid4(),
        )
        second = self.stage(request)
        self.assertIn(self.therapist.client.get(second.media_path, headers=headers).status_code, (403, 404))
        self.now = expires
        self.assertEqual(self.therapist.client.get(recording.media_path, headers=headers).status_code, 403)

    def test_member_natural_expiry_denies_while_recording_and_object_grant_remain_valid(self) -> None:
        request = self.stage_request()
        recording = self.stage(
            SyntheticRecordingInput(
                input_path=request.input_path,
                child_id=request.child_id,
                actor_id=request.actor_id,
                purpose="service",
                retention_until=self.now + timedelta(hours=3),
                operation_id=uuid4(),
            )
        )
        expires = self.now + timedelta(hours=2)
        self.save_grant(0, "configured", expires_at=expires)
        self.save_grant(1, "active", expires_at=expires)
        self.now = self.therapist.member.expires_at
        headers = {"X-Organization-ID": self.org_id}
        self.assertEqual(self.therapist.client.get(recording.media_path, headers=headers).status_code, 403)
        self.assertEqual(self.owner.client.get(recording.media_path).status_code, 200)
