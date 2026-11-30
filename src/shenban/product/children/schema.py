import sqlite3


def migrate_relations(connection: sqlite3.Connection) -> None:
    connection.execute("BEGIN IMMEDIATE")
    columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(guardian_children)")}
    if "archived_at" not in columns:
        connection.execute("ALTER TABLE guardian_children ADD COLUMN archived_at REAL")
    if "archive_reason" not in columns:
        connection.execute("ALTER TABLE guardian_children ADD COLUMN archive_reason TEXT")
