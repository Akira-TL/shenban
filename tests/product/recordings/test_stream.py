from shenban.product.access import ProductAccess
from shenban.product.errors import ProductError
from shenban.product.identity import provision_identity
from shenban.product.identity.models import LoginRequest, Role
from shenban.product.recordings.access import RecordingMediaAccess

from .support import RecordingCase


class RecordingStreamTests(RecordingCase):
    def test_a_captured_permit_cannot_be_reused_with_another_real_session(self) -> None:
        recording = self.stage()
        access = ProductAccess(self.settings, lambda: self.now)
        service = RecordingMediaAccess(access)
        owner_session = access.identities.authenticate(
            self.owner.client.cookies.get(self.settings.cookie_name), self.now
        )
        snapshot = service.authorize(owner_session, recording.recording_id, "service", None)
        issued = provision_identity(self.settings, "其他会话", (Role.GUARDIAN,), clock=lambda: self.now)
        with self.client() as other:
            login = other.post(
                "/api/v1/session/login", json=LoginRequest(credential=issued.credential).model_dump(by_alias=True)
            )
            self.assertEqual(login.status_code, 200)
            session = access.identities.authenticate(other.cookies.get(self.settings.cookie_name), self.now)
            with self.assertRaises(ProductError) as denied:
                service.revalidate(snapshot.permit, session)
            self.assertEqual(denied.exception.status, 403)
