import base64
import sqlite3
from binascii import Error as Base64Error
from datetime import UTC, datetime
from uuid import UUID

from shenban.product.collections.authority import CollectionScope
from shenban.product.collections.models import CollectionCursor, CollectionView
from shenban.product.collections.plans.models import PlanKind
from shenban.product.errors import ProductError

SCHEMA = """
CREATE TABLE IF NOT EXISTS product_collections (
    collection_id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    family_id TEXT NOT NULL REFERENCES product_families(family_id),
    relationship_id TEXT NOT NULL,
    relationship_revision INTEGER NOT NULL,
    service_consent_id TEXT NOT NULL REFERENCES product_consents(consent_id),
    service_revision INTEGER NOT NULL,
    data_origin TEXT NOT NULL CHECK(data_origin IN ('real','synthetic')),
    kind TEXT NOT NULL CHECK(kind IN ('recognition','voice')),
    collection_plan_version_id TEXT NOT NULL,
    consent_id TEXT NOT NULL REFERENCES product_consents(consent_id),
    status TEXT NOT NULL CHECK(status IN ('draft','discarded')),
    revision INTEGER NOT NULL CHECK(revision>=1),
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    created_by TEXT NOT NULL REFERENCES identity_users(user_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS product_collections_active ON product_collections(
    child_id,kind,relationship_id,relationship_revision,service_consent_id,service_revision,consent_id
) WHERE status='draft';
CREATE INDEX IF NOT EXISTS product_collections_child_order ON product_collections(child_id,created_at,collection_id);
CREATE TABLE IF NOT EXISTS product_collection_confirmed_items (
    collection_id TEXT NOT NULL REFERENCES product_collections(collection_id),
    item_id TEXT NOT NULL,
    sample_id TEXT NOT NULL UNIQUE,
    PRIMARY KEY(collection_id,item_id)
);
CREATE TABLE IF NOT EXISTS product_collection_operations (
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    operation_id TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('create','discard')),
    request_digest TEXT NOT NULL,
    collection_id TEXT NOT NULL REFERENCES product_collections(collection_id),
    PRIMARY KEY(actor_id,operation_id)
);
"""

MATCH = """
WHERE child_id=? AND family_id=? AND relationship_id=? AND relationship_revision=?
  AND service_consent_id=? AND service_revision=? AND data_origin=?
  AND ((kind='recognition' AND consent_id=?) OR (kind='voice' AND consent_id=?))
"""


def consent_key(scope: CollectionScope, kind: PlanKind) -> str | None:
    current = scope.consent(kind)
    return str(current) if current is not None else None


def workspace_keys(scope: CollectionScope) -> tuple[str, str, str, int, str, int, str]:
    workspace = scope.workspace
    return (
        workspace.activity.child_id,
        workspace.activity.family_id,
        workspace.relationship_id,
        workspace.relationship_revision,
        workspace.consent_id,
        workspace.consent_revision,
        workspace.activity.data_origin,
    )


def scope_parameters(scope: CollectionScope) -> tuple[str | int | None, ...]:
    return (*workspace_keys(scope), consent_key(scope, "recognition"), consent_key(scope, "voice"))


def projection(connection: sqlite3.Connection, row: sqlite3.Row) -> CollectionView:
    items = connection.execute(
        "SELECT item_id FROM product_collection_confirmed_items WHERE collection_id=? ORDER BY item_id",
        (row["collection_id"],),
    )
    return CollectionView(
        collection_id=UUID(row["collection_id"]),
        child_id=UUID(row["child_id"]),
        kind=row["kind"],
        collection_plan_version_id=UUID(row["collection_plan_version_id"]),
        consent_id=UUID(row["consent_id"]),
        status=row["status"],
        confirmed_item_ids=tuple(UUID(item[0]) for item in items),
        created_at=datetime.fromtimestamp(row["created_at"], UTC),
        updated_at=datetime.fromtimestamp(row["updated_at"], UTC),
        created_by=UUID(row["created_by"]),
        revision=row["revision"],
    )


def decode_cursor(token: str | None, scope: CollectionScope, kind: PlanKind | None) -> CollectionCursor | None:
    if token is None:
        return None
    workspace = scope.workspace
    try:
        decoded = base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
        cursor = CollectionCursor.model_validate_json(decoded)
        if (
            str(cursor.actor_id) == workspace.activity.actor_id
            and str(cursor.child_id) == workspace.activity.child_id
            and cursor.kind == kind
            and str(cursor.service_consent_id) == workspace.consent_id
            and cursor.recognition_consent_id == scope.consent("recognition")
            and cursor.voice_consent_id == scope.consent("voice")
        ):
            return cursor
    except (Base64Error, TypeError, ValueError):
        pass
    raise ProductError(422, "VALIDATION_FAILED", "分页位置与当前儿童、采集用途或授权不符。")


def encode_cursor(row: CollectionView, scope: CollectionScope, kind: PlanKind | None) -> str:
    value = CollectionCursor(
        actor_id=UUID(scope.workspace.activity.actor_id),
        child_id=row.child_id,
        kind=kind,
        service_consent_id=UUID(scope.workspace.consent_id),
        recognition_consent_id=scope.consent("recognition"),
        voice_consent_id=scope.consent("voice"),
        created_at=row.created_at,
        collection_id=row.collection_id,
    )
    return base64.urlsafe_b64encode(value.model_dump_json().encode()).decode().rstrip("=")


def page(
    connection: sqlite3.Connection,
    scope: CollectionScope,
    kind: PlanKind | None,
    after: CollectionCursor | None,
    limit: int,
) -> tuple[CollectionView, ...]:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    boundary = after.created_at.timestamp() if after is not None else None
    identifier = str(after.collection_id) if after is not None else None
    rows = cursor.execute(
        "SELECT * FROM product_collections "
        + MATCH
        + " AND (? IS NULL OR kind=?) AND (? IS NULL OR (created_at,collection_id)<(?,?)) "
        "ORDER BY created_at DESC,collection_id DESC LIMIT ?",
        (*scope_parameters(scope), kind, kind, boundary, boundary, identifier, limit),
    )
    return tuple(projection(connection, row) for row in rows)


def find(
    connection: sqlite3.Connection,
    scope: CollectionScope,
    *,
    identifier: UUID | None = None,
    draft_kind: PlanKind | None = None,
) -> CollectionView | None:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    if identifier is not None:
        query, key = " AND collection_id=?", str(identifier)
    elif draft_kind is not None:
        query, key = " AND status='draft' AND kind=?", draft_kind
    else:
        raise ValueError("查询采集批次需要批次标识或采集类型")
    row = cursor.execute(
        "SELECT * FROM product_collections " + MATCH + query, (*scope_parameters(scope), key)
    ).fetchone()
    return projection(connection, row) if row is not None else None
