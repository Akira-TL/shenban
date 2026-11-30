import sqlite3
import stat
from datetime import datetime, timedelta
from uuid import UUID

from shenban.product.avatars.models import AvatarRecord
from shenban.product.avatars.storage.files import PrivateFiles

TEMPORARY_TTL = timedelta(minutes=10)


def cleanup(connection: sqlite3.Connection, files: PrivateFiles, now: datetime) -> int:
    connection.row_factory = sqlite3.Row
    rows = connection.execute("SELECT * FROM product_avatar_assets").fetchall()
    records = tuple(AvatarRecord.model_validate(dict(row)) for row in rows)
    removed = 0
    retained: set[str] = set()
    for record in records:
        obsolete = record.committed_child_id is None and record.expires_at <= now
        if record.committed_child_id is not None:
            reference = connection.execute(
                "SELECT 1 FROM product_children WHERE child_id = ? AND avatar_asset_id = ?",
                (record.committed_child_id, record.asset_id),
            ).fetchone()
            obsolete = reference is None
        if obsolete:
            files.remove(record.asset_id)
            connection.execute("DELETE FROM product_avatar_assets WHERE asset_id = ?", (record.asset_id,))
            removed += 1
        else:
            retained.add(record.asset_id)
    cutoff = (now - TEMPORARY_TTL).timestamp()
    for path in files.root.iterdir():
        if path.suffix != ".webp":
            continue
        try:
            identifier = str(UUID(path.stem))
        except ValueError:
            continue
        if identifier != path.stem or identifier in retained:
            continue
        try:
            metadata = path.lstat()
        except FileNotFoundError:
            continue
        if (stat.S_ISREG(metadata.st_mode) or stat.S_ISLNK(metadata.st_mode)) and metadata.st_mtime <= cutoff:
            removed += int(files.remove(identifier))
    return removed
