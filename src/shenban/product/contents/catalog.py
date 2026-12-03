import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import UUID

from shenban.product.contents.models import AssetRef, ContentDetail, ContentVersion, Mime, StoredAsset
from shenban.product.contents.package import Snapshot
from shenban.product.contents.paging import CatalogCursor, Filters
from shenban.product.contents.schema import initialize
from shenban.product.contents.storage import available, object_root, verified_bytes
from shenban.product.database import Clock, ProductSettings, connect
from shenban.product.errors import ApiModel, ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import expired

VISIBLE_LATEST = (
    "FROM content_versions v JOIN content_publications p USING(version_id) "
    "LEFT JOIN content_withdrawals w USING(version_id) WHERE w.version_id IS NULL "
    "AND p.valid_from <= ? AND (p.expires_at IS NULL OR p.expires_at > ?) AND (? OR v.origin = 'real') "
    "AND NOT EXISTS (SELECT 1 FROM content_versions n JOIN content_publications np USING(version_id) "
    "WHERE n.content_id = v.content_id AND n.version > v.version) "
)


class CatalogEntry(ApiModel):
    summary: ContentVersion
    media: tuple[StoredAsset, ...]


@dataclass(frozen=True)
class CatalogPage:
    versions: tuple[ContentVersion, ...]
    next_cursor: str | None


class ContentCatalog:
    def __init__(self, settings: ProductSettings, clock: Clock) -> None:
        self.settings = settings
        self.clock = clock
        self.root = object_root(settings)
        initialize(settings)

    def synthetic(self, session: ActiveSession) -> bool:
        return self.settings.allow_synthetic_data and session.identity.identity_provider == "local_research"

    @contextmanager
    def reading(self) -> Iterator[sqlite3.Connection]:
        try:
            with connect(self.settings) as connection:
                connection.row_factory = sqlite3.Row
                connection.execute("BEGIN")
                yield connection
        except (sqlite3.Error, OSError, ValueError):
            raise ProductError(503, "SERVICE_UNAVAILABLE", "目录版本资料暂时无法读取", retryable=True) from None

    def current_summary(self, entry: CatalogEntry) -> ContentVersion:
        missing = tuple(asset.asset_id for asset in entry.media if not available(self.root, asset))
        return entry.summary.model_copy(update={"available": not missing, "unavailable_asset_ids": missing})

    def session_time(self, session: ActiveSession) -> float:
        now = self.clock()
        if session.expires_at <= now:
            raise expired()
        return now.timestamp()

    def page_is_visible(self, session: ActiveSession, versions: tuple[ContentVersion, ...]) -> bool:
        if not versions:
            return True
        identifiers = tuple(str(version.version_id) for version in versions)
        placeholders = ",".join("?" for _ in identifiers)
        with self.reading() as conn:
            now = self.session_time(session)
            count = conn.execute(
                "SELECT count(*) " + VISIBLE_LATEST + f"AND v.version_id IN ({placeholders})",
                (now, now, self.synthetic(session), *identifiers),
            ).fetchone()[0]
        return count == len(identifiers)

    def page(self, session: ActiveSession, filters: Filters, limit: int, token: str | None) -> CatalogPage:
        actor = UUID(session.identity.user_id)
        cursor = CatalogCursor.read(token, actor, filters) if token is not None else None
        ceiling = cursor.ceiling if cursor else None
        boundary = cursor.published_at.timestamp() if cursor else None
        for _ in range(2):
            with self.reading() as conn:
                if ceiling is None:
                    ceiling = int(
                        conn.execute("SELECT coalesce(max(sequence),0) FROM content_publications").fetchone()[0]
                    )
                now = self.session_time(session)
                rows = conn.execute(
                    "SELECT p.entry " + VISIBLE_LATEST + "AND p.sequence <= ? AND v.type = ? AND v.locale = ? "
                    "AND (? IS NULL OR v.category = ?) AND (? IS NULL OR v.age_band = ?) "
                    "AND (? IS NULL OR (p.published_at,p.version_id) < (?,?)) "
                    "ORDER BY p.published_at DESC,p.version_id DESC LIMIT ?",
                    (
                        now,
                        now,
                        self.synthetic(session),
                        ceiling,
                        filters.type,
                        filters.locale.casefold(),
                        filters.category,
                        filters.category,
                        filters.age_band,
                        filters.age_band,
                        boundary,
                        boundary,
                        str(cursor.version_id) if cursor else "",
                        limit + 1,
                    ),
                ).fetchall()
                versions = tuple(self.current_summary(CatalogEntry.model_validate_json(row[0])) for row in rows[:limit])
            if not self.page_is_visible(session, versions):
                continue
            next_cursor = None
            if len(rows) > limit:
                last = versions[-1]
                next_cursor = CatalogCursor(
                    actor_id=actor,
                    filters=filters,
                    ceiling=ceiling,
                    published_at=last.published_at,
                    version_id=last.version_id,
                ).encode()
            return CatalogPage(versions, next_cursor)
        raise ProductError(503, "SERVICE_UNAVAILABLE", "目录授权或版本正在更新，请重新读取", retryable=True)

    def published(
        self, conn: sqlite3.Connection, session: ActiveSession, version_id: UUID, *, with_content: bool = True
    ) -> sqlite3.Row:
        fields = "p.entry,v.snapshot," if with_content else ""
        row: sqlite3.Row | None = conn.execute(
            "SELECT " + fields + "p.valid_from,p.expires_at,w.version_id AS withdrawn FROM content_versions v "
            "JOIN content_publications p USING(version_id) LEFT JOIN content_withdrawals w USING(version_id) "
            "WHERE v.version_id = ? AND (? OR v.origin = 'real')",
            (str(version_id), self.synthetic(session)),
        ).fetchone()
        now = self.session_time(session)
        if row is None:
            raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可读取的已发布内容版本")
        if row["withdrawn"] is not None:
            raise ProductError(410, "RESOURCE_EXPIRED", "此内容版本已经下架，原版本引用仍保留")
        if row["valid_from"] > now or (row["expires_at"] is not None and row["expires_at"] <= now):
            raise ProductError(410, "RESOURCE_EXPIRED", "此内容版本当前没有有效的版权授权")
        return row

    def require_current(self, session: ActiveSession, version_id: UUID) -> None:
        with self.reading() as conn:
            self.published(conn, session, version_id, with_content=False)

    def detail(self, session: ActiveSession, version_id: UUID) -> ContentDetail:
        with self.reading() as conn:
            row = self.published(conn, session, version_id)
            entry = CatalogEntry.model_validate_json(row["entry"])
            summary = self.current_summary(entry)
            if not summary.available:
                raise ProductError(503, "SERVICE_UNAVAILABLE", "本版本的媒体缺失或与审核资料不符", retryable=True)
            content = Snapshot.model_validate_json(row["snapshot"])
            refs = tuple(
                AssetRef(
                    **asset.model_dump(),
                    version_id=version_id,
                    url=f"/api/v1/contents/{version_id}/assets/{asset.asset_id}",
                )
                for asset in entry.media
            )
            detail = ContentDetail(**summary.model_dump(), pages=content.pages, items=content.items, asset_refs=refs)
        self.require_current(session, version_id)
        return detail

    def asset(self, session: ActiveSession, version_id: UUID, asset_id: UUID) -> tuple[Mime, bytes]:
        with self.reading() as conn:
            entry = CatalogEntry.model_validate_json(self.published(conn, session, version_id)["entry"])
            selected = next((asset for asset in entry.media if asset.asset_id == asset_id), None)
            if selected is None:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "本内容版本未绑定指定媒体")
            try:
                payload = verified_bytes(self.root, selected)
            except (OSError, ValueError):
                raise ProductError(
                    503, "SERVICE_UNAVAILABLE", "本版本的媒体缺失或已改变，请重新核对", retryable=True
                ) from None
        self.require_current(session, version_id)
        return selected.mime, payload
