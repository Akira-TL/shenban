import hashlib
import sqlite3
from uuid import UUID, uuid4

from shenban.product.access import ProductAccess
from shenban.product.child_workspace.access import require_child_activity
from shenban.product.consents.current import effective_consents
from shenban.product.database import connect
from shenban.product.deletion_requests.schema import SCHEMA as DELETION_SCHEMA
from shenban.product.deletion_requests.schema import prepare_expression_erasure
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.models import (
    AudioInput,
    CreateExpression,
    ExpressionOperation,
    ExpressionSession,
    PhraseInput,
    SceneChoices,
    TextInput,
    candidate_ids,
)
from shenban.product.expression_sessions.repository import (
    AccessScope,
    child_of,
    lookup_operation,
    read_version,
    save,
    transaction,
)
from shenban.product.expression_sessions.scenes import phrase_choices, select_phrase, selected_scene
from shenban.product.expression_sessions.schema import SCHEMA
from shenban.product.expression_sessions.sources import recording_snapshot
from shenban.product.identity.models import ActiveSession
from shenban.product.recordings.access import RecordingMediaAccess


class ExpressionSessions:
    def __init__(self, access: ProductAccess) -> None:
        self.access = access
        self.media = RecordingMediaAccess(access)
        with connect(access.settings) as connection:
            connection.executescript(SCHEMA)
            connection.executescript(DELETION_SCHEMA)
            prepare_expression_erasure(connection)

    def scope(self, connection: sqlite3.Connection, session: ActiveSession, child_id: UUID) -> AccessScope:
        now = self.access.clock()
        activity = require_child_activity(
            connection, self.access.settings, self.access.identities, session, str(child_id), now
        )
        consents = effective_consents(connection, activity.primary_guardian_id, "service", now, child_id=str(child_id))
        if len(consents) != 1:
            raise ProductError(403, "GRANT_DENIED", "必要服务同意当前无效")
        return AccessScope(activity, consents[0].consent_id)

    def choices(self, session: ActiveSession, child_id: UUID, scene_id: UUID) -> SceneChoices:
        with transaction(self.access.settings) as connection:
            scope = self.scope(connection, session, child_id)
            scene = selected_scene(connection, scope.activity, scene_id)
            return SceneChoices(
                child_id=child_id, scene_id=scene_id, scene_revision=scene.revision, phrases=phrase_choices(scene)
            )

    def read(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        scope: AccessScope,
        session_id: UUID,
        *,
        original: bool,
    ) -> ExpressionSession:
        view = read_version(connection, scope, session_id, original=original)
        if view.recording_id is not None:
            snapshot = recording_snapshot(connection, self.media, session, scope.activity, view.recording_id)
            if snapshot != view.recording_snapshot:
                raise ProductError(409, "REVISION_CONFLICT", "表达会话引用的录音版本已变化")
        if view.candidates and not view.candidate_ids:
            return view.model_copy(update={"candidate_ids": candidate_ids(view.session_id, view.candidates)})
        return view

    def owned(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        expression: UUID,
        *,
        media: bool = False,
    ) -> ExpressionSession:
        scope = self.scope(connection, session, child_of(connection, expression))
        view = read_version(connection, scope, expression, original=False)
        if view.created_by != UUID(scope.activity.actor_id):
            raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前账号可操作的表达会话")
        return self.read(connection, session, scope, expression, original=False) if media else view

    def current(self, session: ActiveSession, child_id: UUID, expression_id: UUID) -> ExpressionSession:
        with transaction(self.access.settings) as connection:
            scope = self.scope(connection, session, child_id)
            return self.read(connection, session, scope, expression_id, original=False)

    def operation(self, session: ActiveSession, child_id: UUID, operation_id: UUID) -> ExpressionOperation:
        with transaction(self.access.settings) as connection:
            scope = self.scope(connection, session, child_id)
            old = lookup_operation(connection, scope.activity.actor_id, operation_id)
            if old is None or old.child_id != str(child_id):
                raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前儿童下本人可读取的表达操作")
            result = self.read(connection, session, scope, old.session_id, original=True)
            return ExpressionOperation(operation_id=operation_id, child_id=child_id, result=result)

    def create(
        self, session: ActiveSession, child_id: UUID, body: CreateExpression, operation_id: UUID, request_id: str
    ) -> ExpressionSession:
        digest = hashlib.sha256(body.model_dump_json(by_alias=True, exclude_none=True).encode()).hexdigest()
        with transaction(self.access.settings, write=True) as connection:
            scope = self.scope(connection, session, child_id)
            old = lookup_operation(connection, scope.activity.actor_id, operation_id)
            if old is not None:
                if old.child_id != str(child_id) or old.request_digest != digest:
                    raise ProductError(409, "IDEMPOTENCY_MISMATCH", "此操作标识已用于其他儿童或不同输入")
                return self.read(connection, session, scope, old.session_id, original=True)
            scene = selected_scene(connection, scope.activity, body.scene_id)
            phrase = select_phrase(scene, body) if isinstance(body, PhraseInput) else None
            audio = (
                recording_snapshot(connection, self.media, session, scope.activity, body.recording_id)
                if isinstance(body, AudioInput)
                else None
            )
            source_text = body.text if isinstance(body, TextInput) else (phrase.text if phrase else None)
            now = self.access.clock()
            result = ExpressionSession(
                session_id=uuid4(),
                child_id=child_id,
                scene_id=body.scene_id,
                scene_snapshot=scene,
                source=body.source,
                source_text=source_text,
                edit_draft=source_text,
                phrase_id=phrase.phrase_id if phrase else None,
                recording_id=audio.recording_id if audio else None,
                recording_snapshot=audio,
                status="submitted" if audio else "awaiting_confirmation",
                revision=1,
                created_at=now,
                updated_at=now,
                created_by=UUID(scope.activity.actor_id),
                data_origin=scope.activity.data_origin,
            )
            save(connection, scope, result, operation_id, digest, request_id)
            return result
