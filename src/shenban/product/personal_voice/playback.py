import hashlib
import sqlite3
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.errors import ProductError
from shenban.product.expression_sessions.playback.models import (
    PlaybackAttempt,
    PlaybackEvent,
    PlaybackInput,
    PlaybackReceipt,
    VoiceDirectory as Presets,
)
from shenban.product.expression_sessions.playback.render import VOICE_ID, RenderedAudio
from shenban.product.expression_sessions.playback.service import PlaybackService, audit, receipt, strict_confirmation
from shenban.product.expression_sessions.repository import transaction
from shenban.product.expression_sessions.service import ExpressionSessions
from shenban.product.identity.models import ActiveSession
from shenban.product.personal_voice import store
from shenban.product.personal_voice.gateway import VoiceGateway, unavailable
from shenban.product.personal_voice.models import VoiceDirectory, VoiceReference
from shenban.product.personal_voice.profiles import VoiceProfiles
from shenban.product.responses import ApiReply, response_meta


class VoicePlayback(PlaybackService):
    def __init__(self, expressions: ExpressionSessions, profiles: VoiceProfiles) -> None:
        super().__init__(expressions)
        self.profiles = profiles

    def create(
        self,
        session: ActiveSession,
        expression: UUID,
        body: PlaybackInput,
        key: UUID,
        request_id: str,
    ) -> PlaybackReceipt:
        if body.voice_id == VOICE_ID or body.target == "device":
            return super().create(session, expression, body, key, request_id)
        digest = hashlib.sha256(body.model_dump_json().encode()).hexdigest()
        gateway = VoiceGateway.configured()
        reference = VoiceReference(voice_id=body.voice_id, voice_version=body.voice_version)
        with transaction(self.settings, write=True) as connection:
            view = self.expressions.owned(connection, session, expression)
            strict_confirmation(view, body.confirmed_revision)
            self.profiles.require_voice(connection, session, view.child_id, reference, gateway)
            actor = str(view.created_by)
            previous = connection.execute(
                "SELECT playback_id,session_id,request_digest FROM product_playback_attempts "
                "WHERE actor_id=? AND operation_id=?",
                (actor, str(key)),
            ).fetchone()
            if previous is not None:
                if previous[1:] != (str(expression), digest):
                    raise ProductError(409, "IDEMPOTENCY_MISMATCH", "此操作标识已用于不同的播放请求。")
                return receipt(UUID(previous[0]))
            now = self.access.clock()
            value = PlaybackAttempt(
                playback_id=uuid4(),
                child_id=view.child_id,
                session_id=expression,
                confirmed_revision=body.confirmed_revision,
                voice_id=body.voice_id,
                voice_version_id=body.voice_version,
                status="requested",
                created_at=now,
                revision=1,
            )
            connection.execute(
                "INSERT INTO product_playback_attempts "
                "(playback_id,session_id,actor_id,operation_id,request_digest,snapshot_json) VALUES (?,?,?,?,?,?)",
                (
                    str(value.playback_id),
                    str(expression),
                    actor,
                    str(key),
                    digest,
                    value.model_dump_json(by_alias=True),
                ),
            )
            audit(connection, value, actor, request_id, "playback.requested", now.timestamp())
            return receipt(value.playback_id)

    def audio(self, session: ActiveSession, identifier: UUID) -> RenderedAudio:
        with transaction(self.settings) as connection:
            value, current, text = self.owned(connection, session, identifier)
            self.streamable(value)
        if value.voice_id == VOICE_ID:
            return super().audio(session, identifier)
        gateway = VoiceGateway.configured()
        reference = VoiceReference(voice_id=value.voice_id, voice_version=value.voice_version_id)

        def authorize(connection: sqlite3.Connection) -> store.Profile | None:
            live, latest, confirmed = self.owned(connection, session, identifier)
            self.streamable(live)
            if latest.session_id != current.session_id or confirmed != text:
                raise unavailable()
            return self.profiles.require_voice(connection, session, live.child_id, reference, VoiceGateway.configured())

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
            authorize(connection)
            updated, _, _ = self.owned(connection, session, identifier)
            if updated.duration_ms is None:
                self.save(connection, updated.model_copy(update={"duration_ms": rendered.duration_ms}))
            elif updated.duration_ms != rendered.duration_ms:
                raise unavailable()
        return rendered


def mount_voice_playback(router: APIRouter, expressions: ExpressionSessions, profiles: VoiceProfiles) -> None:
    service = VoicePlayback(expressions, profiles)
    access = expressions.access

    @router.get("/children/{child_id}/voices")
    def voices(
        child_id: UUID,
        request: Request,
        response: Response,
        include_personal: Annotated[bool, Query(alias="includePersonal")] = False,
    ) -> ApiReply[Presets | VoiceDirectory]:
        session = access.session(request)
        value = profiles.directory(session, child_id) if include_personal else service.voices(session, child_id)
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    @router.post("/expression-sessions/{session_id}/playbacks", status_code=202)
    def create(
        session_id: UUID,
        body: PlaybackInput,
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID, Header()],
    ) -> ApiReply[PlaybackReceipt]:
        session = access.write(request)
        meta = response_meta(response, access.clock)
        value = service.create(session, session_id, body, idempotency_key, meta.request_id)
        meta.revision, meta.operation_id = 1, str(idempotency_key)
        return ApiReply(data=value, meta=meta)

    @router.get("/playbacks/{playback_id}/audio", response_class=Response)
    def audio(playback_id: UUID, request: Request) -> Response:
        rendered = service.audio(access.session(request), playback_id)
        return Response(
            rendered.payload,
            media_type="audio/wav",
            headers={"Cache-Control": "private, no-store", "Cross-Origin-Resource-Policy": "same-origin"},
        )

    @router.post("/playbacks/{playback_id}/events")
    def event(
        playback_id: UUID,
        body: PlaybackEvent,
        request: Request,
        response: Response,
    ) -> ApiReply[PlaybackAttempt]:
        session = access.write(request)
        meta = response_meta(response, access.clock)
        value = service.event(session, playback_id, body, meta.request_id)
        meta.revision, meta.operation_id = value.revision, str(body.event_id)
        return ApiReply(data=value, meta=meta)
