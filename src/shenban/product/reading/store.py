import hashlib
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import UUID, uuid4

from shenban.product.access import ProductAccess
from shenban.product.audit_schema import AuditDiff
from shenban.product.child_workspace.access import ActivityAuthority, ChildActivity, require_activity_authority
from shenban.product.contents.catalog import CatalogEntry, ContentCatalog
from shenban.product.contents.package import Snapshot
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.reading.models import ProgressWrite, ReadingProgress, SavedDraft, ToolDrafts
from shenban.product.reading.schema import SCHEMA


class ReadingStore:
    def __init__(self, access: ProductAccess) -> None:
        self.access = access
        self.catalog = ContentCatalog(access.settings, access.clock)
        with connect(access.settings) as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def transaction(self, write: bool = False) -> Iterator[sqlite3.Connection]:
        try:
            with connect(self.access.settings) as conn:
                conn.row_factory = sqlite3.Row
                conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield conn
        except (sqlite3.Error, OSError, ValueError):
            raise ProductError(
                503, "SERVICE_UNAVAILABLE", "阅读资料暂时无法核对，请稍后重新读取", retryable=True
            ) from None

    def authority(self, conn: sqlite3.Connection, session: ActiveSession, child: UUID) -> ActivityAuthority:
        return require_activity_authority(
            conn, self.access.settings, self.access.identities, session, str(child), self.access.clock()
        )

    def activity(self, conn: sqlite3.Connection, session: ActiveSession, child: UUID) -> ChildActivity:
        return self.authority(conn, session, child).activity

    def book(self, conn: sqlite3.Connection, session: ActiveSession, version: UUID, origin: str) -> Snapshot:
        row = self.catalog.published(conn, session, version)
        entry = CatalogEntry.model_validate_json(row["entry"])
        if entry.summary.type != "book" or (origin == "real" and entry.summary.data_origin != "real"):
            raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前儿童可阅读的绘本版本")
        if not self.catalog.current_summary(entry).available:
            raise ProductError(503, "SERVICE_UNAVAILABLE", "本书版本的插画或配音暂不可用，请稍后重试", retryable=True)
        return Snapshot.model_validate_json(row["snapshot"])

    def read(self, session: ActiveSession, child: UUID, version: UUID) -> tuple[ReadingProgress, datetime]:
        with self.transaction() as conn:
            activity = self.activity(conn, session, child)
            book = self.book(conn, session, version, activity.data_origin)
            result = progress(conn, child, UUID(activity.actor_id), version, len(book.pages))
        with self.transaction() as conn:
            authority = self.authority(conn, session, child)
            if authority.activity != activity:
                raise ProductError(403, "GRANT_DENIED", "儿童阅读范围已变化，请重新进入书页")
            publication = self.catalog.published(conn, session, version, with_content=False)
            cache_until = min(session.expires_at, authority.expires_at or session.expires_at)
            if publication["expires_at"] is not None:
                cache_until = min(cache_until, datetime.fromtimestamp(publication["expires_at"], UTC))
        return result, cache_until

    def save(
        self, session: ActiveSession, child: UUID, version: UUID, body: ProgressWrite, key: UUID | None, request_id: str
    ) -> ReadingProgress:
        with self.transaction(True) as conn:
            activity = self.activity(conn, session, child)
            book = self.book(conn, session, version, activity.data_origin)
            if body.page_index >= len(book.pages):
                raise ProductError(422, "VALIDATION_FAILED", "页码超出这本书的实际页数")
            if body.tool_draft is not None and body.tool_draft.page_id != book.pages[body.page_index].page_id:
                raise ProductError(422, "VALIDATION_FAILED", "草稿所指书页与本版本页码不一致")
            actor = UUID(activity.actor_id)
            current = progress(conn, child, actor, version, len(book.pages))
            digest = hashlib.sha256(body.model_dump_json(by_alias=True).encode()).hexdigest()
            self.activity(conn, session, child)
            self.catalog.published(conn, session, version, with_content=False)
            if key is not None:
                prev = conn.execute(
                    "SELECT child_id,book_version_id,body_digest,revision FROM book_reading_saves "
                    "WHERE actor_id=? AND operation_id=?",
                    (str(actor), str(key)),
                ).fetchone()
                if prev is not None:
                    if tuple(prev)[:3] != (str(child), str(version), digest):
                        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "原提交标识已用于其他阅读保存")
                    if prev["revision"] == current.revision:
                        return current
                    raise conflict(current.revision)
            if current.revision != body.expected_revision:
                raise conflict(current.revision)
            now = self.access.clock().timestamp()
            revision = current.revision + 1
            identifiers = (str(child), str(version))
            conn.execute(
                "INSERT INTO book_reading_progress "
                "(child_id,book_version_id,page_index,page_count,revision,created_at,updated_at,created_by) "
                "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(child_id,book_version_id) DO UPDATE SET "
                "page_index=excluded.page_index,updated_at=excluded.updated_at,revision=excluded.revision",
                (*identifiers, body.page_index, len(book.pages), revision, now, now, str(actor)),
            )
            if (edit := body.tool_draft) is not None:
                if edit.text:
                    conn.execute(
                        "INSERT INTO book_reading_drafts (child_id,book_version_id,page_id,page_index,tool,text) "
                        "VALUES (?,?,?,?,?,?) ON CONFLICT(child_id,book_version_id,page_id,tool) "
                        "DO UPDATE SET text=excluded.text",
                        (*identifiers, str(edit.page_id), body.page_index, edit.tool, edit.text),
                    )
                else:
                    conn.execute(
                        "DELETE FROM book_reading_drafts WHERE child_id=? AND book_version_id=? "
                        "AND page_id=? AND tool=?",
                        (*identifiers, str(edit.page_id), edit.tool),
                    )
            if key is not None:
                conn.execute(
                    "INSERT INTO book_reading_saves VALUES (?,?,?,?,?,?)",
                    (str(actor), str(key), *identifiers, digest, revision),
                )
            fields = ("pageIndex", "toolDraft") if body.tool_draft is not None else ("pageIndex",)
            conn.execute(
                "INSERT INTO product_audit_events (audit_id,actor_id,org_id,child_id,resource_type,resource_id,"
                "action,diff,purpose,request_id,server_time,result) VALUES (?,?,NULL,?,'reading_progress',?,"
                "'reading.saved',?,'service',?,?,'success')",
                (
                    str(uuid4()),
                    str(actor),
                    *identifiers,
                    AuditDiff(fields=fields, revision=revision).model_dump_json(),
                    request_id,
                    now,
                ),
            )
            return progress(conn, child, actor, version, len(book.pages))


def conflict(revision: int) -> ProductError:
    return ProductError(409, "REVISION_CONFLICT", "阅读进度已更新，请核对最新内容再保存", current_revision=revision)


def progress(conn: sqlite3.Connection, child: UUID, actor: UUID, version: UUID, count: int) -> ReadingProgress:
    identifiers = (str(child), str(version))
    row = conn.execute(
        "SELECT * FROM book_reading_progress WHERE child_id=? AND book_version_id=?", identifiers
    ).fetchone()
    drafts = conn.execute(
        "SELECT page_id,page_index,tool,text FROM book_reading_drafts WHERE child_id=? AND book_version_id=? "
        "ORDER BY page_index,tool",
        identifiers,
    ).fetchall()
    entries = tuple(
        SavedDraft(page_id=d["page_id"], page_index=d["page_index"], tool=d["tool"], text=d["text"]) for d in drafts
    )
    return ReadingProgress(
        child_id=child,
        actor_id=actor,
        book_version_id=version,
        page_index=row["page_index"] if row else 0,
        page_count=count,
        tool_draft=ToolDrafts(entries=entries) if entries else None,
        revision=row["revision"] if row else 0,
        created_at=datetime.fromtimestamp(row["created_at"], UTC) if row else None,
        updated_at=datetime.fromtimestamp(row["updated_at"], UTC) if row else None,
        created_by=row["created_by"] if row else None,
    )
