import sqlite3
from datetime import datetime


def clear_expired_logs(conn: sqlite3.Connection, now: datetime) -> None:
    conn.execute(
        "UPDATE product_ops_log_exports SET payload_json=NULL WHERE expires_at<=? AND payload_json IS NOT NULL",
        (now.timestamp(),),
    )


def invalidate_member_logs(conn: sqlite3.Connection, org_id: str, user_id: str, now: datetime) -> None:
    if (
        conn.execute(
            "SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name='product_ops_log_exports'"
        ).fetchone()
        is None
    ):
        return
    conn.execute(
        "UPDATE product_ops_log_exports SET payload_json=NULL,expires_at=MIN(expires_at,?) "
        "WHERE org_id=? AND owner_id=? AND (payload_json IS NOT NULL OR expires_at>?)",
        (now.timestamp(), org_id, user_id, now.timestamp()),
    )
