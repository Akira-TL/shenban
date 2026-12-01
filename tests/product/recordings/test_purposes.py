from shenban.product.access import ProductAccess
from shenban.product.children.models import ConsentView
from shenban.product.consents.models import RevokeConsent
from shenban.product.errors import ProductError
from shenban.product.recordings.access import RecordingMediaAccess
from shenban.product.responses import ApiReply

from .support import OrganizationRecordingCase


class RecordingPurposeTests(OrganizationRecordingCase):
    include_model_improvement = True

    def test_optional_purpose_requires_both_object_authorization_and_current_consent(self) -> None:
        recording = self.stage(self.stage_request("model_improvement"))
        ordinary = self.stage()
        self.assertEqual(len(recording.consent_ids), 2)
        self.activate_grant()
        headers = {"X-Organization-ID": self.org_id}
        self.assertEqual(self.therapist.client.get(recording.media_path, headers=headers).status_code, 403)
        self.save_grant(2, "configured", purposes=("service", "model_improvement"))
        self.save_grant(3, "active", purposes=("service", "model_improvement"))
        self.assertEqual(self.therapist.client.get(recording.media_path, headers=headers).status_code, 200)
        access = ProductAccess(self.settings, lambda: self.now)
        service = RecordingMediaAccess(access)
        session = access.identities.authenticate(self.therapist.client.cookies.get(self.settings.cookie_name), self.now)
        permit = service.authorize(session, recording.recording_id, "model_improvement", self.org_id).permit
        response = self.owner.client.get(f"/api/v1/children/{self.owner.child.child_id}/consents")
        consents = ApiReply[tuple[ConsentView, ...]].model_validate_json(response.content).data
        optional = next(item for item in consents if item.purpose == "model_improvement")
        revoked = self.owner.client.post(
            f"/api/v1/consents/{optional.consent_id}/revoke",
            json=RevokeConsent(reason="测试明确撤回可选用途", expected_revision=optional.revision).model_dump(
                by_alias=True
            ),
            headers=self.owner.headers(),
        )
        self.assertEqual(revoked.status_code, 200)
        self.assertEqual(self.therapist.client.get(recording.media_path, headers=headers).status_code, 403)
        self.assertEqual(self.owner.client.get(recording.media_path).status_code, 403)
        with self.assertRaises(ProductError):
            service.revalidate(permit)
        self.assertEqual(self.owner.client.get(ordinary.media_path).status_code, 200)
