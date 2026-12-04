import sqlite3
from dataclasses import dataclass
from unicodedata import name
from uuid import UUID

from shenban.product.contents.catalog import CatalogEntry, ContentCatalog
from shenban.product.contents.models import Origin, PracticeItem, ScenarioStep, StoredAsset
from shenban.product.contents.package import Snapshot
from shenban.product.contents.storage import available
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession


@dataclass(frozen=True)
class CourseMaterial:
    snapshot: Snapshot
    media: tuple[StoredAsset, ...]
    published: bool


@dataclass(frozen=True)
class ExampleMaterial:
    label: str
    audio_asset_id: UUID | None
    synthetic_reference_text: str | None = None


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
    published = row["entry"] is not None
    media = CatalogEntry.model_validate_json(row["entry"]).media if published else ()
    return CourseMaterial(snapshot, media, published)


def example_material(course: CourseMaterial, item_id: UUID) -> ExampleMaterial | None:
    for item in course.snapshot.items:
        if item.item_id == item_id:
            if isinstance(item, ScenarioStep):
                return ExampleMaterial(item.prompt, None)
            return ExampleMaterial(item.text, item.audio_asset_id, synthetic_reference(course, item))
    for page in course.snapshot.pages:
        if page.page_id == item_id:
            return ExampleMaterial(page.text, page.audio_asset_id)
    return None


def synthetic_reference(course: CourseMaterial, item: PracticeItem) -> str | None:
    language = course.snapshot.locale.partition("-")[0].lower()
    if not course.published or item.kind == "phoneme" or language not in ("zh", "cmn"):
        return None
    ideographs = ("CJK UNIFIED IDEOGRAPH", "CJK COMPATIBILITY IDEOGRAPH")
    return item.text if any(name(char, "").startswith(ideographs) for char in item.text) else None


def reference_url(catalog: ContentCatalog, course: CourseMaterial, asset_id: UUID | None) -> str | None:
    asset = next((asset for asset in course.media if asset.asset_id == asset_id and asset.mime == "audio/wav"), None)
    if asset is None or not available(catalog.root, asset):
        return None
    return f"/api/v1/contents/{course.snapshot.version_id}/assets/{asset.asset_id}"
