import asyncio
from collections.abc import Callable
from dataclasses import dataclass

import anyio
from starlette.types import Message, Scope

from shenban.product.access import ProductAccess
from shenban.product.errors import ProductError
from shenban.product.identity.models import IdentityResponse, LogoutRequest
from shenban.product.recordings.access import RecordingMediaAccess
from shenban.product.recordings.models import RecordingView
from shenban.product.recordings.streaming import MediaStreamAborted, PreparedMedia, RecordingStreamResponse

from .support import OrganizationRecordingCase


@dataclass
class Trace:
    status: int | None = None
    blocks: int = 0
    byte_count: int = 0
    completed: bool = False


async def transmit(prepared: PreparedMedia, trace: Trace, after_first: Callable[[], None]) -> None:
    async def receive() -> Message:
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        if message["type"] == "http.response.start":
            trace.status = int(message["status"])
        if message["type"] == "http.response.body":
            body = message.get("body", b"")
            if isinstance(body, bytes) and body:
                trace.blocks += 1
                trace.byte_count += len(body)
                if trace.blocks == 1:
                    await anyio.to_thread.run_sync(after_first)
            if not message.get("more_body", False):
                trace.completed = True

    scope: Scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"}, "method": "GET"}
    await RecordingStreamResponse(prepared)(scope, receive, send)


class RecordingStreamGrantTests(OrganizationRecordingCase):
    def prepared(self, recording: RecordingView) -> PreparedMedia:
        access = ProductAccess(self.settings, lambda: self.now)
        service = RecordingMediaAccess(access)
        session = access.identities.authenticate(self.therapist.client.cookies.get(self.settings.cookie_name), self.now)
        authorization = service.authorize(session, recording.recording_id, "service", self.org_id)
        return PreparedMedia(service, session, authorization, None)

    def assert_aborted(self, prepared: PreparedMedia, trace: Trace, action: Callable[[], None]) -> None:
        with self.assertRaises(MediaStreamAborted):
            asyncio.run(transmit(prepared, trace, action))
        self.assertEqual((trace.status, trace.blocks, trace.completed), (200, 1, False))
        self.assertLess(trace.byte_count, prepared.authorization.record.view.byte_size)
        self.assertEqual(prepared.audio.descriptor, -1)

    def test_stream_and_task_remain_bound_to_original_grant_even_if_another_is_valid(self) -> None:
        recording = self.stage()
        self.activate_grant()
        self.save_grant(0, "configured", subject_type="person", subject_id=self.therapist.user_id)
        person = self.save_grant(1, "active", subject_type="person", subject_id=self.therapist.user_id)
        prepared, trace = self.prepared(recording), Trace()
        self.assertEqual(prepared.authorization.permit.grant_id, person.grant_id)

        def revoke() -> None:
            self.save_grant(person.revision, "revoked", subject_type="person", subject_id=self.therapist.user_id)

        self.assert_aborted(prepared, trace, revoke)
        with self.assertRaises(ProductError):
            prepared.service.revalidate(prepared.authorization.permit)
        response = self.therapist.client.get(recording.media_path, headers={"X-Organization-ID": self.org_id})
        self.assertEqual(response.status_code, 200)

    def test_stream_stops_after_original_organization_grant_revocation(self) -> None:
        recording = self.stage()
        active = self.activate_grant()
        prepared, trace = self.prepared(recording), Trace()

        def revoke() -> None:
            self.save_grant(active.revision, "revoked")

        self.assert_aborted(prepared, trace, revoke)
        self.assertEqual(
            self.therapist.client.get(recording.media_path, headers={"X-Organization-ID": self.org_id}).status_code, 403
        )

    def test_stream_stops_after_real_session_logout(self) -> None:
        recording = self.stage()
        self.activate_grant()
        prepared, trace = self.prepared(recording), Trace()

        def logout() -> None:
            me = IdentityResponse.model_validate_json(self.therapist.client.get("/api/v1/me").content)
            response = self.therapist.client.post(
                "/api/v1/session/logout",
                json=LogoutRequest(session_id=me.meta.session_id).model_dump(by_alias=True),
                headers={"X-CSRF-Token": me.meta.csrf_token},
            )
            self.assertEqual(response.status_code, 204)

        self.assert_aborted(prepared, trace, logout)
