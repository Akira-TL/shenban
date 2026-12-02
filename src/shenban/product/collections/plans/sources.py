import sqlite3
from datetime import datetime
from pathlib import Path
from uuid import UUID

from pydantic import ValidationError

from shenban.product.collections.plans.models import CollectionPlanManifest, PublishedPlanItem
from shenban.product.contents.catalog import CatalogEntry
from shenban.product.contents.models import ContentVersion, PracticeItem
from shenban.product.contents.package import Snapshot
from shenban.product.contents.storage import available
from shenban.product.errors import ProductError

SYLLABLE_CATEGORIES = frozenset(("音节", "单音节", "syllable"))


def _published_items(
    connection: sqlite3.Connection,
    root: Path,
    plan: CollectionPlanManifest,
    version_id: UUID,
    now: datetime,
) -> tuple[ContentVersion, dict[UUID, PracticeItem]]:
    row = connection.execute(
        "SELECT v.snapshot,p.entry,p.published_at,p.valid_from,p.expires_at,w.version_id "
        "FROM content_versions v JOIN content_publications p USING(version_id) "
        "LEFT JOIN content_withdrawals w USING(version_id) WHERE v.version_id=? AND v.origin=? "
        "AND length(p.license_document)>0 AND length(p.review_document)>0",
        (str(version_id), plan.data_origin),
    ).fetchone()
    if row is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "计划所引用的内容版本尚未发布或资料来源不符")
    snapshot, entry_json, published_at, valid_from, expires_at, withdrawn = row
    at = now.timestamp()
    if withdrawn is not None or published_at > at or valid_from > at or (expires_at is not None and expires_at <= at):
        raise ProductError(410, "RESOURCE_EXPIRED", "计划所引用的内容已下架或当前版权许可无效")
    try:
        source = Snapshot.model_validate_json(snapshot)
        entry = CatalogEntry.model_validate_json(entry_json)
    except ValidationError:
        raise ProductError(503, "SERVICE_UNAVAILABLE", "计划所引用的内容版本资料无法核验") from None

    version = entry.summary
    if (
        source.version_id != version_id
        or version.version_id != version_id
        or source.data_origin != plan.data_origin
        or version.data_origin != plan.data_origin
        or source.type != version.type
        or source.locale != version.locale
        or source.age_range != version.age_range
        or source.category != version.category
        or source.assets != entry.media
    ):
        raise ProductError(503, "SERVICE_UNAVAILABLE", "计划所引用的内容与发布快照不符")
    if (
        version.locale.casefold() != plan.locale.casefold()
        or version.age_range.min_years > plan.age_range.min_years
        or version.age_range.max_years < plan.age_range.max_years
    ):
        raise ProductError(422, "VALIDATION_FAILED", "计划语言与适用年龄须在所引用内容的审核范围内")
    if not all(available(root, asset) for asset in entry.media):
        raise ProductError(503, "SERVICE_UNAVAILABLE", "计划所引用的内容媒体缺失或已改变", retryable=True)
    return version, {item.item_id: item for item in source.items if isinstance(item, PracticeItem)}


def resolve_items(
    connection: sqlite3.Connection, root: Path, plan: CollectionPlanManifest, now: datetime
) -> tuple[PublishedPlanItem, ...]:
    versions: dict[UUID, tuple[ContentVersion, dict[UUID, PracticeItem]]] = {}
    selected: list[PublishedPlanItem] = []
    for reference in plan.items:
        version_id = reference.content_version_id
        if version_id not in versions:
            versions[version_id] = _published_items(connection, root, plan, version_id, now)
        version, items = versions[version_id]
        expected_type = "phoneme" if reference.category == "syllable" else reference.category
        item = items.get(reference.item_id)
        if (
            item is None
            or item.kind != expected_type
            or version.type != expected_type
            or (reference.category == "syllable" and version.category.casefold() not in SYLLABLE_CATEGORIES)
        ):
            raise ProductError(422, "VALIDATION_FAILED", "采集题目与所引用内容版本的题目标识或已审核类型不符")
        selected.append(
            PublishedPlanItem(
                item_id=item.item_id,
                category=reference.category,
                content_version_id=version_id,
                text=item.text,
                audio_asset_id=item.audio_asset_id,
            )
        )
    return tuple(selected)
