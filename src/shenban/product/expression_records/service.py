import hashlib
import sqlite3
from uuid import UUID, uuid4

from shenban.product.access import ProductAccess
from shenban.product.audit_schema import AuditDiff
from shenban.product.child_workspace.access import ActivityAuthority, guardian_authority
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.expression_records.models import ExpressionRecord, RecordFilters, RecordPatch
from shenban.product.expression_records.repository import (
    SCHEMA,
    SavedRecord,
    by_id,
    decode_cursor,
    effective,
    encode_cursor,
    page_records,
)
from shenban.product.expression_sessions.repository import transaction
from shenban.product.identity.models import ActiveSession
from shenban.product.recordings.access import RecordingMediaAccess


def missing() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "没有当前账号可查看的表达记录。")


class ExpressionRecords:
    def __init__(self, access: ProductAccess, media: RecordingMediaAccess) -> None:
        self.access = access
        self.media = media
        with connect(access.settings) as connection:
            connection.executescript(SCHEMA)

    def scope(self, connection: sqlite3.Connection, session: ActiveSession, child_id: str) -> ActivityAuthority:
        now = self.access.clock()
        actor = self.access.identities.current_identity(connection, session, now)
        return guardian_authority(connection, self.access.settings, actor, child_id, actor.user_id, now)

    def record_scope(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        identifier: UUID,
    ) -> ActivityAuthority:
        row = connection.execute(
            "SELECT child_id FROM product_expression_records WHERE record_id=?", (str(identifier),)
        ).fetchone()
        if row is None:
            raise missing()
        try:
            return self.scope(connection, session, row[0])
        except ProductError as error:
            if error.status in (403, 404):
                raise missing() from None
            raise

    def item(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        identifier: UUID,
    ) -> tuple[ActivityAuthority, SavedRecord]:
        scope = self.record_scope(connection, session, identifier)
        selected = by_id(connection, scope, identifier)
        if selected is None:
            raise missing()
        return scope, selected

    def page(
        self, session: ActiveSession, child_id: UUID, filters: RecordFilters, cursor: str | None, limit: int
    ) -> tuple[tuple[ExpressionRecord, ...], str | None]:
        with transaction(self.access.settings) as connection:
            scope = self.scope(connection, session, str(child_id))
            current = effective(filters, scope)
            after = decode_cursor(cursor, scope, current)
            items = page_records(connection, scope, current, after, limit + 1)
        expected = items[:limit]
        following = encode_cursor(expected[-1], scope, current) if len(items) > limit else None
        return expected, following

    def detail(self, session: ActiveSession, identifier: UUID) -> ExpressionRecord:
        with transaction(self.access.settings) as connection:
            _, item = self.item(connection, session, identifier)
        recording = item.recording_id
        if recording is None:
            return item.view
        try:
            media = self.media.metadata(session, str(recording), None)
        except ProductError as error:
            if error.status not in (403, 404, 409, 410, 503):
                raise
            media = None
        with transaction(self.access.settings) as connection:
            _, latest = self.item(connection, session, identifier)
        if (
            media is None
            or latest.recording_id != recording
            or media.child_id != str(latest.view.child_id)
            or media.purpose != "service"
        ):
            return latest.view
        return latest.view.model_copy(
            update={
                "recording_id": recording,
                "audio_url": f"/api/v1/recordings/{recording}/media?purpose=service",
            }
        )

    def update(
        self, session: ActiveSession, identifier: UUID, body: RecordPatch, key: UUID, request_id: str
    ) -> ExpressionRecord:
        digest = hashlib.sha256(body.model_dump_json(exclude_none=True).encode()).hexdigest()
        with transaction(self.access.settings, write=True) as connection:
            scope, item = self.item(connection, session, identifier)
            actor = scope.activity.actor_id
            replay = connection.execute(
                "SELECT record_id,request_digest,revision FROM product_expression_record_operations "
                "WHERE actor_id=? AND operation_id=?",
                (actor, str(key)),
            ).fetchone()
            if replay is not None:
                if replay[:2] != (str(identifier), digest):
                    raise ProductError(409, "IDEMPOTENCY_MISMATCH", "此操作编号已用于不同的记录修订。")
                original = by_id(connection, scope, identifier, replay[2])
                if original is None:
                    raise ProductError(503, "SERVICE_UNAVAILABLE", "原修订回执暂时无法核对。")
                return original.view
            view = item.view
            if view.revision != body.expected_revision:
                raise ProductError(
                    409, "REVISION_CONFLICT", "这条表达记录已有新版本，请先核对。", current_revision=view.revision
                )
            revised = self.append_revision(connection, item, body, actor, key, request_id)
            connection.execute(
                "INSERT INTO product_expression_record_operations"
                " (actor_id,operation_id,record_id,request_digest,revision) VALUES (?,?,?,?,?)",
                (actor, str(key), str(identifier), digest, revised.revision),
            )
            return revised

    def append_revision(
        self,
        connection: sqlite3.Connection,
        item: SavedRecord,
        body: RecordPatch,
        actor: str,
        key: UUID,
        request_id: str,
    ) -> ExpressionRecord:
        current = item.view
        text = body.confirmed_text if body.confirmed_text is not None else current.confirmed_text
        category = body.category if body.category is not None else current.category
        if (text, category) == (current.confirmed_text, current.category):
            return current
        updated = current.model_copy(
            update={
                "confirmed_text": text,
                "category": category,
                "revision": current.revision + 1,
            }
        )
        now = self.access.clock().timestamp()
        record = str(updated.record_id)
        connection.execute(
            "INSERT INTO product_expression_record_versions"
            " (record_id,revision,confirmed_revision,confirmed_text,text_hash,category,"
            " selected_candidate_id,committed_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (
                record,
                updated.revision,
                item.confirmed_revision,
                text,
                hashlib.sha256(text.encode()).hexdigest(),
                category,
                item.selected_candidate_id if text == current.confirmed_text else None,
                now,
            ),
        )
        connection.execute(
            "INSERT INTO product_expression_record_edits(record_id,revision,actor_id,operation_id) VALUES (?,?,?,?)",
            (record, updated.revision, actor, str(key)),
        )
        changed = tuple(
            field
            for field, value, previous in (
                ("confirmedText", text, current.confirmed_text),
                ("category", category, current.category),
            )
            if value != previous
        )
        diff = AuditDiff(fields=changed, revision=updated.revision)
        connection.execute(
            "INSERT INTO product_audit_events (audit_id,actor_id,org_id,child_id,resource_type,resource_id,action,diff,"
            "purpose,request_id,server_time,result) VALUES "
            "(?,?,NULL,?,'expression_record',?,'expression_record.revised',?,'service',?,?,'success')",
            (str(uuid4()), actor, str(updated.child_id), record, diff.model_dump_json(by_alias=True), request_id, now),
        )
        return updated
