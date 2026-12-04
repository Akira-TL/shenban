import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from threading import Event, Thread
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, FastAPI, Header, Query, Request, Response
from starlette.concurrency import run_in_threadpool

from shenban.product.devices.bindings import DeviceBindings
from shenban.product.devices.media.recording_store import require_idle as require_capture_idle
from shenban.product.devices.media.store import Command, Transfer
from shenban.product.devices.media.withdrawn_playback import WithdrawnPlaybackStops
from shenban.product.devices.store import BindingRecord
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.models import ExpressionSession
from shenban.product.expression_sessions.playback.device import DeviceCommand, DevicePlaybackView, not_configured
from shenban.product.expression_sessions.playback.models import (
    PlaybackAttempt,
    PlaybackEvent,
    PlaybackInput,
    PlaybackReceipt,
    Target,
    VoiceDirectory as Presets,
)
from shenban.product.expression_sessions.playback.render import RenderedAudio, find_preset
from shenban.product.expression_sessions.playback.service import PlaybackService
from shenban.product.expression_sessions.repository import transaction
from shenban.product.expression_sessions.service import ExpressionSessions
from shenban.product.identity.models import ActiveSession
from shenban.product.personal_voice import store
from shenban.product.personal_voice.device_playback import DevicePlayback
from shenban.product.personal_voice.gateway import VoiceGateway, unavailable
from shenban.product.personal_voice.models import VoiceDirectory, VoiceReference
from shenban.product.personal_voice.profiles import VoiceProfiles, not_ready, require_same_voice
from shenban.product.responses import ApiReply, response_meta


class VoicePlayback(PlaybackService):
    def __init__(self, expressions: ExpressionSessions, profiles: VoiceProfiles) -> None:
        super().__init__(expressions)
        self.profiles = profiles

    def require_voice(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        view: ExpressionSession,
        voice_id: UUID,
        voice_version: UUID,
    ) -> None:
        if find_preset(voice_id) is not None:
            super().require_voice(connection, session, view, voice_id, voice_version)
            return
        reference = VoiceReference(voice_id=voice_id, voice_version=voice_version)
        self.profiles.require_voice(connection, session, view.child_id, reference, VoiceGateway.configured())

    def attempt_profile(
        self, connection: sqlite3.Connection, session: ActiveSession, value: PlaybackAttempt
    ) -> store.Profile:
        reference = VoiceReference(voice_id=value.voice_id, voice_version=value.voice_version_id)
        current = self.profiles.require_voice(connection, session, value.child_id, reference, VoiceGateway.configured())
        original = connection.execute(
            "SELECT voice_revision FROM product_voice_playback_revisions WHERE playback_id=?",
            (str(value.playback_id),),
        ).fetchone()
        if current is None or original is None or current.voice.revision != original[0]:
            raise not_ready("原播报的声线启停状态已变化，请重新发起播报。")
        return current

    def require_attempt_voice(
        self, connection: sqlite3.Connection, session: ActiveSession, view: ExpressionSession, attempt: PlaybackAttempt
    ) -> None:
        if find_preset(attempt.voice_id) is not None:
            super().require_attempt_voice(connection, session, view, attempt)
        else:
            self.attempt_profile(connection, session, attempt)

    def reserve(
        self,
        connection: sqlite3.Connection,
        view: ExpressionSession,
        body: PlaybackInput,
        key: UUID,
        request_id: str,
    ) -> PlaybackAttempt:
        personal = find_preset(body.voice_id) is None
        first_request = (
            personal
            and connection.execute(
                "SELECT 1 FROM product_playback_attempts WHERE actor_id=? AND operation_id=?",
                (str(view.created_by), str(key)),
            ).fetchone()
            is None
        )
        attempt = super().reserve(connection, view, body, key, request_id)
        if first_request:
            profile = store.profile(connection, attempt.voice_id)
            if profile is None or (profile.voice.child_id, profile.voice.version_id) != (
                attempt.child_id,
                attempt.voice_version_id,
            ):
                raise not_ready("原播报的个人声线已变化，请重新选择。")
            connection.execute(
                "INSERT INTO product_voice_playback_revisions (playback_id,voice_revision) VALUES (?,?)",
                (str(attempt.playback_id), profile.voice.revision),
            )
        if body.target == "device" and body.device_id is not None:
            existing = connection.execute(
                "SELECT 1 FROM product_device_playbacks WHERE playback_id=?", (str(attempt.playback_id),)
            ).fetchone()
            if existing is None:
                require_capture_idle(connection, body.device_id, self.access.clock())
        return attempt

    def render(self, session: ActiveSession, identifier: UUID, target: Target) -> RenderedAudio:
        with transaction(self.settings) as connection:
            value, current, text = self.owned(connection, session, identifier)
            self.require_target(value, target)
            self.streamable(value)
        if find_preset(value.voice_id) is not None:
            return super().render(session, identifier, target)
        gateway = VoiceGateway.configured()
        reference = VoiceReference(voice_id=value.voice_id, voice_version=value.voice_version_id)

        def authorize(connection: sqlite3.Connection) -> store.Profile | None:
            live, latest, confirmed = self.owned(connection, session, identifier)
            self.require_target(live, target)
            self.streamable(live)
            if latest.session_id != current.session_id or confirmed != text:
                raise unavailable()
            return self.attempt_profile(connection, session, live)

        def authorize_request() -> store.Profile | None:
            with transaction(self.settings) as connection:
                return authorize(connection)

        profile = authorize_request()
        if profile is None or gateway is None or gateway.approval != profile.inputs.approval:
            raise unavailable()
        rendered = self.profiles.render_personal(
            gateway,
            profile,
            reference,
            identifier,
            text,
            authorize_request,
            expression=current.session_id,
            confirmed_revision=value.confirmed_revision,
        )
        with transaction(self.settings, write=True) as connection:
            require_same_voice(profile, authorize(connection))
            updated, _, _ = self.owned(connection, session, identifier)
            if updated.duration_ms is None:
                self.save(connection, updated.model_copy(update={"duration_ms": rendered.duration_ms}))
            elif updated.duration_ms != rendered.duration_ms:
                raise unavailable()
        return rendered


class InterlockedDevicePlayback(DevicePlayback):
    def checked(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        identifier: UUID,
        item: Command,
    ) -> tuple[PlaybackAttempt, Transfer, BindingRecord]:
        attempt, run, record = super().checked(connection, session, identifier, item)
        if item.action in ("start", "resume"):
            require_capture_idle(connection, record.view.device_id, self.access.clock())
        return attempt, run, record


def mount_voice_playback(
    router: APIRouter,
    expressions: ExpressionSessions,
    profiles: VoiceProfiles,
    bindings: DeviceBindings | None = None,
) -> None:
    service = VoicePlayback(expressions, profiles)
    access = expressions.access
    devices = InterlockedDevicePlayback(service, bindings) if bindings is not None else None

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if bindings is None or not bindings.adapter.configured:
            yield
            return
        stop = Event()
        stops = WithdrawnPlaybackStops(service, bindings)
        worker = Thread(target=stops.maintain, args=(stop,), name="device-withdrawal-stops", daemon=True)
        worker.start()
        try:
            yield
        finally:
            stop.set()
            await run_in_threadpool(worker.join)

    routes = APIRouter(lifespan=lifespan)

    def device_service(session: ActiveSession) -> DevicePlayback:
        if session.demo_portal:
            raise ProductError(403, "GRANT_DENIED", "直达演示会话无法使用外设播报。")
        if devices is None:
            raise not_configured()
        return devices

    @routes.get("/children/{child_id}/voices")
    def voices(
        child_id: UUID,
        request: Request,
        response: Response,
        include_personal: Annotated[bool, Query(alias="includePersonal")] = True,
    ) -> ApiReply[Presets | VoiceDirectory]:
        session = access.session(request)
        value = profiles.directory(session, child_id) if include_personal else service.voices(session, child_id)
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    @routes.post("/expression-sessions/{session_id}/playbacks", status_code=202)
    def create(
        session_id: UUID,
        body: PlaybackInput,
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID, Header()],
    ) -> ApiReply[PlaybackReceipt | DevicePlaybackView]:
        session = access.write(request)
        if len(request.headers.getlist("idempotency-key")) != 1:
            raise ProductError(422, "VALIDATION_FAILED", "每次播报只能提供一个请求编号。")
        meta = response_meta(response, access.clock)
        value: PlaybackReceipt | DevicePlaybackView
        if body.target == "device":
            value = device_service(session).reserve(session, session_id, body, idempotency_key, meta.request_id)
            meta.revision = value.revision
        else:
            value = service.create(session, session_id, body, idempotency_key, meta.request_id)
            meta.revision = 1
        meta.operation_id = str(idempotency_key)
        return ApiReply(data=value, meta=meta)

    @routes.get("/playbacks/{playback_id}/audio", response_class=Response)
    def audio(playback_id: UUID, request: Request) -> Response:
        rendered = service.audio(access.session(request), playback_id)
        return Response(
            rendered.payload,
            media_type="audio/wav",
            headers={"Cache-Control": "private, no-store", "Cross-Origin-Resource-Policy": "same-origin"},
        )

    @routes.post("/playbacks/{playback_id}/events")
    def event(
        playback_id: UUID,
        body: PlaybackEvent,
        request: Request,
        response: Response,
    ) -> ApiReply[PlaybackAttempt]:
        session = access.write(request)
        meta = response_meta(response, access.clock)
        with transaction(access.settings) as connection:
            attempt = service.owned_record(connection, session, playback_id)
        if attempt.target == "device":
            value = device_service(session).event(session, playback_id, body, meta.request_id)
        else:
            value = service.event(session, playback_id, body, meta.request_id)
        meta.revision, meta.operation_id = value.revision, str(body.event_id)
        meta.server_time = access.clock()
        return ApiReply(data=value, meta=meta)

    @routes.post("/playbacks/{playback_id}/device-commands", status_code=202)
    def device_command(
        playback_id: UUID,
        body: DeviceCommand,
        request: Request,
        response: Response,
        background: BackgroundTasks,
    ) -> ApiReply[DevicePlaybackView]:
        session = access.write(request)
        target = device_service(session)
        meta = response_meta(response, access.clock)
        value, queued = target.queue(session, playback_id, body, meta.request_id)
        if queued:
            background.add_task(target.dispatch, session, playback_id, body.command_id)
        meta.revision, meta.operation_id = value.revision, str(body.command_id)
        return ApiReply(data=value, meta=meta)

    @routes.get("/playbacks/{playback_id}/device-status")
    def device_status(playback_id: UUID, request: Request, response: Response) -> ApiReply[DevicePlaybackView]:
        session = access.session(request)
        value = device_service(session).status(session, playback_id)
        return ApiReply(data=value, meta=response_meta(response, access.clock, revision=value.revision))

    router.include_router(routes)
