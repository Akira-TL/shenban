import sqlite3
from dataclasses import dataclass
from uuid import UUID

from shenban.product.contents.catalog import CatalogEntry, ContentCatalog
from shenban.product.contents.models import Origin, ScenarioStep, StoredAsset
from shenban.product.contents.package import Snapshot
from shenban.product.contents.storage import available
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession


@dataclass(frozen=True)
class CourseMaterial:
    snapshot: Snapshot
    media: tuple[StoredAsset, ...]


def course_material(
    conn: sqlite3.Connection, catalog: ContentCatalog, session: ActiveSession, origin: Origin, version_id: UUID
) -> CourseMaterial | None:
    row: sqlite3.Row | None
    try:
        row = catalog.published(conn, session, version_id)
    except ProductError as error:
        if error.status == 404:
            return None
        if error.status != 410:
            raise
        row = conn.execute(
            "SELECT v.snapshot, NULL AS entry FROM content_versions v "
            "JOIN content_publications p USING(version_id) WHERE v.version_id=? AND v.origin=?",
            (str(version_id), origin),
        ).fetchone()
        if row is None:
            return None
    snapshot = Snapshot.model_validate_json(row["snapshot"])
    if (snapshot.version_id, snapshot.data_origin) != (version_id, origin):
        return None
    media = () if row["entry"] is None else CatalogEntry.model_validate_json(row["entry"]).media
    return CourseMaterial(snapshot, media)


def item_label_and_audio(snapshot: Snapshot, item_id: UUID) -> tuple[str, UUID | None] | None:
    for item in snapshot.items:
        if item.item_id == item_id:
            return (item.prompt, None) if isinstance(item, ScenarioStep) else (item.text, item.audio_asset_id)
    for page in snapshot.pages:
        if page.page_id == item_id:
            return page.text, page.audio_asset_id
    return None


def reference_url(catalog: ContentCatalog, course: CourseMaterial, asset_id: UUID | None) -> str | None:
    asset = next((asset for asset in course.media if asset.asset_id == asset_id and asset.mime == "audio/wav"), None)
    if asset is None or not available(catalog.root, asset):
        return None
    return f"/api/v1/contents/{course.snapshot.version_id}/assets/{asset.asset_id}"
