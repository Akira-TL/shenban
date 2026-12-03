import base64
from datetime import UTC, datetime
from uuid import UUID

from pydantic import AwareDatetime

from shenban.product.contents.catalog import CatalogEntry
from shenban.product.errors import ApiModel, ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.reading.models import ShelfBook
from shenban.product.reading.store import ReadingStore


class ShelfCursor(ApiModel):
    child: UUID
    actor: UUID
    time: AwareDatetime
    version: UUID

    def encode(self) -> str:
        return base64.urlsafe_b64encode(self.model_dump_json().encode()).decode().rstrip("=")

    @classmethod
    def parse(cls, token: str, child: UUID, actor: UUID) -> "ShelfCursor":
        try:
            raw = base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
            cursor = cls.model_validate_json(raw)
            if (cursor.child, cursor.actor) != (child, actor) or cursor.encode() != token:
                raise ValueError
            return cursor
        except ValueError:
            raise ProductError(422, "VALIDATION_FAILED", "书架位置与当前儿童或账号不一致") from None


def shelf(
    store: ReadingStore, session: ActiveSession, child: UUID, limit: int, token: str | None
) -> tuple[tuple[ShelfBook, ...], str | None]:
    with store.transaction() as conn:
        scope = store.activity(conn, session, child)
        actor = UUID(scope.actor_id)
        cursor = ShelfCursor.parse(token, child, actor) if token is not None else None
        time = cursor.time.timestamp() if cursor else None
        rows = conn.execute(
            "SELECT r.* FROM book_reading_progress r JOIN content_versions v ON v.version_id=r.book_version_id "
            "WHERE r.child_id=? AND (v.origin='real' OR ?) AND (? IS NULL OR "
            "(r.updated_at,r.book_version_id)<(?,?)) ORDER BY r.updated_at DESC,r.book_version_id DESC LIMIT ?",
            (
                str(child),
                scope.data_origin == "synthetic" and store.catalog.synthetic(session),
                time,
                time,
                str(cursor.version) if cursor else "",
                limit + 1,
            ),
        ).fetchall()
        entries: list[ShelfBook] = []
        for row in rows[:limit]:
            version = UUID(row["book_version_id"])
            value = ShelfBook(
                child_id=child,
                actor_id=actor,
                book_version_id=version,
                page_index=row["page_index"],
                page_count=row["page_count"],
                revision=row["revision"],
                updated_at=datetime.fromtimestamp(row["updated_at"], UTC),
                status="unavailable",
            )
            try:
                entry = CatalogEntry.model_validate_json(store.catalog.published(conn, session, version)["entry"])
                summary = store.catalog.current_summary(entry)
                if summary.available:
                    value.status = "available"
                    value.title, value.cover_asset_id = summary.title, summary.cover_asset_id
                else:
                    value.reason = "本书插画或配音暂不可用"
            except ProductError as error:
                if error.status not in (404, 410):
                    raise
                value.reason = error.message
            entries.append(value)
    with store.transaction() as conn:
        if store.activity(conn, session, child) != scope:
            raise ProductError(403, "GRANT_DENIED", "儿童书架范围已变化，请重新读取")
        for value in entries:
            if value.status != "available":
                continue
            try:
                store.catalog.published(conn, session, value.book_version_id, with_content=False)
            except ProductError as error:
                if error.status not in (404, 410):
                    raise
                value.status = "unavailable"
                value.title, value.cover_asset_id, value.reason = None, None, error.message
    next_token = None
    if len(rows) > limit:
        last = entries[-1]
        next_token = ShelfCursor(child=child, actor=actor, time=last.updated_at, version=last.book_version_id).encode()
    return tuple(entries), next_token
