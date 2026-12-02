import sqlite3
from datetime import date, datetime
from uuid import UUID

from shenban.product.access import ProductAccess
from shenban.product.child_workspace.access import ActivityAuthority, ChildActivity, bound_authority
from shenban.product.children.age import age_in_timezone
from shenban.product.contents.catalog import CatalogEntry, ContentCatalog
from shenban.product.contents.models import Material
from shenban.product.contents.package import Snapshot
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession


def require_practice_child(
    conn: sqlite3.Connection, access: ProductAccess, session: ActiveSession, child_id: str, now: datetime
) -> ActivityAuthority:
    identity = access.identities.current_identity(conn, session, now)
    return bound_authority(conn, access.settings, access.identities, session, identity, child_id, now)


def approved_material(
    catalog: ContentCatalog,
    conn: sqlite3.Connection,
    session: ActiveSession,
    child: ChildActivity,
    version_id: UUID,
    now: datetime,
) -> Material:
    row = catalog.published(conn, session, version_id)
    entry = CatalogEntry.model_validate_json(row["entry"])
    material = Snapshot.model_validate_json(row["snapshot"])
    if (material.data_origin, entry.summary.data_origin) != (child.data_origin, child.data_origin):
        raise ProductError(404, "RESOURCE_NOT_FOUND", "这个内容版本不属于当前儿童的使用范围")
    if not (material.items or material.pages):
        raise ProductError(422, "VALIDATION_FAILED", "这个内容版本没有审核通过的练习题目")
    profile = conn.execute(
        "SELECT birth_date,age_years FROM product_children WHERE child_id=?", (child.child_id,)
    ).fetchone()
    if profile is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "无法核对当前儿童")
    age = (
        age_in_timezone(date.fromisoformat(profile["birth_date"]), now, child.timezone)
        if profile["birth_date"] is not None
        else profile["age_years"]
    )
    if age is None or not material.age_range.min_years <= age <= material.age_range.max_years:
        raise ProductError(422, "VALIDATION_FAILED", "当前儿童年龄不在该内容版本的适用范围")
    if not catalog.current_summary(entry).available:
        raise ProductError(503, "SERVICE_UNAVAILABLE", "本版本的练习媒体不完整", retryable=True)
    return material
