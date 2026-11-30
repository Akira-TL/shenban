import sqlite3

from shenban.product.avatars.models import AvatarRecord, UploadReceipt
from shenban.product.errors import ProductError


def find_asset(connection: sqlite3.Connection, asset_id: str) -> AvatarRecord | None:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute("SELECT * FROM product_avatar_assets WHERE asset_id = ?", (asset_id,)).fetchone()
    return AvatarRecord.model_validate(dict(row)) if row else None


def require_asset(connection: sqlite3.Connection, asset_id: str) -> AvatarRecord:
    value = find_asset(connection, asset_id)
    if value is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "头像资源不存在或已清理")
    return value


def find_receipt(connection: sqlite3.Connection, owner_id: str, key_digest: str) -> UploadReceipt | None:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute(
        "SELECT * FROM product_avatar_uploads WHERE owner_id = ? AND key_digest = ?", (owner_id, key_digest)
    ).fetchone()
    return UploadReceipt.model_validate(dict(row)) if row else None


def insert_asset(connection: sqlite3.Connection, record: AvatarRecord) -> None:
    connection.execute(
        "INSERT INTO product_avatar_assets "
        "(asset_id, owner_id, scope_child_id, onboarding_consent_id, committed_child_id, width, height, byte_size, "
        "mime_type, created_at, expires_at, data_origin) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            record.asset_id,
            record.owner_id,
            record.scope_child_id,
            record.onboarding_consent_id,
            record.committed_child_id,
            record.width,
            record.height,
            record.byte_size,
            record.mime_type,
            record.created_at.timestamp(),
            record.expires_at.timestamp(),
            record.data_origin,
        ),
    )
