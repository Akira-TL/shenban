import hashlib
import sqlite3
from collections.abc import Callable
from datetime import datetime
from uuid import UUID, uuid4

from shenban.product.audit_schema import AuditDiff
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.models import ExpressionSession
from shenban.product.expression_sessions.playback.models import (
    EventType,
    PlaybackAttempt,
    PlaybackEvent,
    PlaybackInput,
    PlaybackReceipt,
    Status,
    Target,
    VoiceDirectory,
)
from shenban.product.expression_sessions.playback.render import (
    VOICE_ID,
    PresetRenderer,
    RenderedAudio,
    find_preset,
    unavailable,
)
from shenban.product.expression_sessions.repository import transaction
from shenban.product.expression_sessions.service import ExpressionSessions
from shenban.product.identity.models import ActiveSession

SCHEMA = """
CREATE TABLE IF NOT EXISTS product_playback_attempts (
    playback_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES product_expression_sessions(session_id),
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    snapshot_json TEXT NOT NULL,
    UNIQUE(actor_id, operation_id)
);
CREATE TABLE IF NOT EXISTS product_playback_events (
    playback_id TEXT NOT NULL REFERENCES product_playback_attempts(playback_id),
    event_id TEXT NOT NULL,
    event_digest TEXT NOT NULL,
    outcome_json TEXT NOT NULL,
    PRIMARY KEY(playback_id, event_id)
);
"""
ALLOWED: dict[tuple[Status, EventType], Status] = {
    ("requested", "started"): "playing",
    ("playing", "paused"): "paused",
    ("paused", "resumed"): "playing",
    ("playing", "ended"): "ended",
}
ACTIVE = frozenset(("requested", "playing", "paused"))


def receipt(identifier: UUID) -> PlaybackReceipt:
    return PlaybackReceipt(playback_id=identifier, audio_url=f"/api/v1/playbacks/{identifier}/audio")


def strict_confirmation(view: ExpressionSession, revision: int) -> str:
    if view.status != "confirmed" or view.confirmed_revision != revision or not view.confirmed_text:
        raise ProductError(
            409,
            "REVISION_CONFLICT",
            "这条表达尚未确认或已更新，请先核对当前版本。",
            current_revision=view.revision,
        )
    return view.confirmed_text


def next_status(status: Status, event: EventType) -> Status:
    if event in ("stopped", "failed") and status in ACTIVE:
        return event
    next_value = ALLOWED.get((status, event))
    if next_value is None:
        raise ProductError(409, "STATE_TRANSITION_INVALID", "这次播放不能按该顺序更新回执。")
    return next_value


def audit(
    connection: sqlite3.Connection, value: PlaybackAttempt, actor: str, request_id: str, action: str, timestamp: float
) -> None:
    diff = AuditDiff(fields=("status",), revision=value.revision)
    connection.execute(
        "INSERT INTO product_audit_events (audit_id,actor_id,org_id,child_id,resource_type,resource_id,"
        "action,diff,purpose,request_id,server_time,result) VALUES "
        "(?,?,NULL,?,'playback_attempt',?,?,?,'service',?,?,'success')",
        (
            str(uuid4()),
            actor,
            str(value.child_id),
            str(value.playback_id),
            action,
            diff.model_dump_json(by_alias=True),
            request_id,
            timestamp,
        ),
    )


class PlaybackService:
    def __init__(self, expressions: ExpressionSessions) -> None:
        self.expressions = expressions
        self.access = expressions.access
        self.settings = self.access.settings
        self.renderer = PresetRenderer(
            self.settings.database_path.parent, formal_executable=self.settings.formal_preset_espeak_ng
        )
        with connect(self.settings) as connection:
            connection.executescript(SCHEMA)

    def allowed(self, origin: str) -> bool:
        return self.renderer.available(self.settings.allow_synthetic_data, origin)

    def voices(self, session: ActiveSession, child_id: UUID) -> VoiceDirectory:
        with transaction(self.settings) as connection:
            scope = self.expressions.scope(connection, session, child_id)
            ready = self.allowed(scope.activity.data_origin)
        return VoiceDirectory(voices=self.renderer.catalog(ready), selected_voice_id=VOICE_ID if ready else None)

    def create(
        self,
        session: ActiveSession,
        expression: UUID,
        body: PlaybackInput,
        key: UUID,
        request_id: str,
    ) -> PlaybackReceipt:
        with transaction(self.settings, write=True) as connection:
            view = self.expressions.owned(connection, session, expression)
            strict_confirmation(view, body.confirmed_revision)
            if body.target == "device":
                raise ProductError(503, "DEVICE_UNAVAILABLE", "当前没有可确认播放回执的外接设备。")
            self.require_voice(connection, session, view, body.voice_id, body.voice_version)
            value = self.reserve(connection, view, body, key, request_id)
            return receipt(value.playback_id)

    def require_voice(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        view: ExpressionSession,
        voice_id: UUID,
        voice_version: UUID,
    ) -> None:
        preset = find_preset(voice_id)
        if preset is None or preset.version_id != voice_version or not self.allowed(view.data_origin):
            raise unavailable()

    def require_attempt_voice(
        self, connection: sqlite3.Connection, session: ActiveSession, view: ExpressionSession, attempt: PlaybackAttempt
    ) -> None:
        self.require_voice(connection, session, view, attempt.voice_id, attempt.voice_version_id)

    def reserve(
        self,
        connection: sqlite3.Connection,
        view: ExpressionSession,
        body: PlaybackInput,
        key: UUID,
        request_id: str,
    ) -> PlaybackAttempt:
        digest = hashlib.sha256(body.model_dump_json().encode()).hexdigest()
        actor, expression = str(view.created_by), str(view.session_id)
        previous = connection.execute(
            "SELECT session_id,request_digest,snapshot_json FROM product_playback_attempts "
            "WHERE actor_id=? AND operation_id=?",
            (actor, str(key)),
        ).fetchone()
        if previous is not None:
            if previous[0] != expression or previous[1] != digest:
                raise ProductError(409, "IDEMPOTENCY_MISMATCH", "此操作标识已用于不同的播放请求。")
            return PlaybackAttempt.model_validate_json(previous[2])
        now = self.access.clock()
        value = PlaybackAttempt(
            playback_id=uuid4(),
            child_id=view.child_id,
            session_id=view.session_id,
            confirmed_revision=body.confirmed_revision,
            voice_id=body.voice_id,
            voice_version_id=body.voice_version,
            target=body.target,
            device_id=body.device_id,
            status="requested",
            created_at=now,
            revision=1,
        )
        connection.execute(
            "INSERT INTO product_playback_attempts "
            "(playback_id,session_id,actor_id,operation_id,request_digest,snapshot_json) VALUES (?,?,?,?,?,?)",
            (str(value.playback_id), expression, actor, str(key), digest, value.model_dump_json(by_alias=True)),
        )
        audit(connection, value, actor, request_id, "playback.requested", now.timestamp())
        return value

    def owned(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        identifier: UUID,
    ) -> tuple[PlaybackAttempt, ExpressionSession, str]:
        value = self.owned_record(connection, session, identifier)
        current = self.expressions.owned(connection, session, value.session_id)
        if value.child_id != current.child_id:
            raise ProductError(503, "SERVICE_UNAVAILABLE", "播放记录暂时无法核对。")
        return value, current, strict_confirmation(current, value.confirmed_revision)

    def owned_record(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        identifier: UUID,
    ) -> PlaybackAttempt:
        row = connection.execute(
            "SELECT session_id,actor_id,snapshot_json FROM product_playback_attempts WHERE playback_id=?",
            (str(identifier),),
        ).fetchone()
        if row is None or row[1] != session.identity.user_id:
            raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前账号可以读取的播放请求。")
        value = PlaybackAttempt.model_validate_json(row[2])
        if value.playback_id != identifier or value.session_id != UUID(row[0]):
            raise ProductError(503, "SERVICE_UNAVAILABLE", "播放记录暂时无法核对。")
        scope = self.expressions.scope(connection, session, value.child_id)
        if scope.activity.actor_id != row[1]:
            raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前账号可以读取的播放请求。")
        return value

    @staticmethod
    def streamable(value: PlaybackAttempt) -> None:
        if value.status not in ACTIVE:
            raise ProductError(410, "RESOURCE_EXPIRED", "这次播放已结束，请由用户重新发起。")

    def audio(self, session: ActiveSession, identifier: UUID) -> RenderedAudio:
        return self.render(session, identifier, "phone")

    @staticmethod
    def require_target(value: PlaybackAttempt, target: Target) -> None:
        if value.target != target:
            raise ProductError(404, "RESOURCE_NOT_FOUND", "当前输出方式没有这份播放资源。")

    def render(self, session: ActiveSession, identifier: UUID, target: Target) -> RenderedAudio:
        with transaction(self.settings) as connection:
            value, current, text = self.owned(connection, session, identifier)
            self.require_target(value, target)
            self.streamable(value)
            self.require_voice(connection, session, current, value.voice_id, value.voice_version_id)
            preset = find_preset(value.voice_id)
            if preset is None or preset.version_id != value.voice_version_id:
                raise unavailable()
            origin = current.data_origin
        rendered = self.renderer.render(text, preset, origin=origin)
        with transaction(self.settings, write=True) as connection:
            value, current, current_text = self.owned(connection, session, identifier)
            self.require_target(value, target)
            self.streamable(value)
            if (
                current_text != text
                or current.data_origin != origin
                or (value.voice_id, value.voice_version_id) != (preset.voice_id, preset.version_id)
                or not self.allowed(current.data_origin)
            ):
                raise unavailable()
            if value.duration_ms is None:
                self.save(connection, value.model_copy(update={"duration_ms": rendered.duration_ms}))
            elif value.duration_ms != rendered.duration_ms:
                raise unavailable()
        return rendered

    @staticmethod
    def save(connection: sqlite3.Connection, value: PlaybackAttempt) -> None:
        connection.execute(
            "UPDATE product_playback_attempts SET snapshot_json=? WHERE playback_id=?",
            (value.model_dump_json(by_alias=True), str(value.playback_id)),
        )

    def event(
        self,
        session: ActiveSession,
        identifier: UUID,
        body: PlaybackEvent,
        request_id: str,
    ) -> PlaybackAttempt:
        with transaction(self.settings, write=True) as connection:
            value, current, _ = self.owned(connection, session, identifier)
            self.require_target(value, "phone")
            if body.device_receipt is not None:
                raise ProductError(422, "VALIDATION_FAILED", "手机播放应提交本机音频回执。")
            return self.record_event(
                connection,
                value,
                str(current.created_by),
                body,
                request_id,
                self.access.clock(),
                authorize_play=lambda: self.require_attempt_voice(connection, session, current, value),
            )

    def record_event(
        self,
        connection: sqlite3.Connection,
        value: PlaybackAttempt,
        actor: str,
        body: PlaybackEvent,
        request_id: str,
        observed_at: datetime,
        *,
        authorize_play: Callable[[], None] | None = None,
    ) -> PlaybackAttempt:
        identifier = str(value.playback_id)
        digest = hashlib.sha256(body.model_dump_json().encode()).hexdigest()
        duplicate = connection.execute(
            "SELECT event_digest,outcome_json FROM product_playback_events WHERE playback_id=? AND event_id=?",
            (identifier, str(body.event_id)),
        ).fetchone()
        if duplicate is not None:
            if duplicate[0] != digest:
                raise ProductError(409, "IDEMPOTENCY_MISMATCH", "这个事件编号已用于不同回执。")
            return PlaybackAttempt.model_validate_json(duplicate[1])
        if authorize_play is not None and body.type in ("started", "resumed"):
            authorize_play()
        status = next_status(value.status, body.type)
        if body.type == "started" and value.duration_ms is None:
            raise ProductError(409, "STATE_TRANSITION_INVALID", "请先取得对应的实际语音资源。")
        if not value.position_ms <= body.position_ms <= (value.duration_ms or 0):
            raise ProductError(422, "VALIDATION_FAILED", "播放位置超出当前范围。")
        if body.type == "ended" and body.position_ms + 1 < (value.duration_ms or 0):
            raise ProductError(422, "VALIDATION_FAILED", "音频尚未到达自然结束位置。")
        updated = value.model_copy(
            update={
                "status": status,
                "position_ms": body.position_ms,
                "started_at": observed_at if body.type == "started" else value.started_at,
                "ended_at": observed_at if status not in ACTIVE else None,
                "error_code": "PLAYBACK_FAILED" if status == "failed" else None,
                "revision": value.revision + 1,
            }
        )
        self.save(connection, updated)
        connection.execute(
            "INSERT INTO product_playback_events (playback_id,event_id,event_digest,outcome_json) VALUES (?,?,?,?)",
            (identifier, str(body.event_id), digest, updated.model_dump_json(by_alias=True)),
        )
        audit(
            connection,
            updated,
            actor,
            request_id,
            f"playback.{body.type}",
            self.access.clock().timestamp(),
        )
        return updated
