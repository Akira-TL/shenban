import sqlite3

OBSERVATIONS = "product_family_observations"
TABLES = ("product_family_observation_operations", OBSERVATIONS)


def _has_table(connection: sqlite3.Connection, table: str) -> bool:
    found = connection.execute("SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name=?", (table,)).fetchone()
    return found is not None


def count(connection: sqlite3.Connection, child_id: str) -> int:
    if not _has_table(connection, OBSERVATIONS):
        return 0
    row = connection.execute(f"SELECT count(*) FROM main.{OBSERVATIONS} WHERE child_id=?", (child_id,)).fetchone()
    return int(row[0])


def versions(connection: sqlite3.Connection, child_id: str) -> tuple[tuple[str, int], ...]:
    if not _has_table(connection, OBSERVATIONS):
        return ()
    return tuple(
        (str(observation_id), int(revision))
        for observation_id, revision in connection.execute(
            f"SELECT observation_id,revision FROM main.{OBSERVATIONS} WHERE child_id=? ORDER BY observation_id",
            (child_id,),
        )
    )


def erase(connection: sqlite3.Connection, child_id: str) -> None:
    for table in TABLES:
        if _has_table(connection, table):
            connection.execute(f"DELETE FROM main.{table} WHERE child_id=?", (child_id,))


def remains(connection: sqlite3.Connection, child_id: str) -> bool:
    return any(
        _has_table(connection, table)
        and connection.execute(f"SELECT 1 FROM main.{table} WHERE child_id=? LIMIT 1", (child_id,)).fetchone()
        is not None
        for table in TABLES
    )
