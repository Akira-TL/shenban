import sqlite3
from dataclasses import dataclass


def _has_table(connection: sqlite3.Connection, table: str) -> bool:
    found = connection.execute("SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name=?", (table,)).fetchone()
    return found is not None


@dataclass(frozen=True)
class ChildRecords:
    table: str
    key: str
    operations: str

    def count(self, connection: sqlite3.Connection, child_id: str) -> int:
        if not _has_table(connection, self.table):
            return 0
        row = connection.execute(f"SELECT count(*) FROM main.{self.table} WHERE child_id=?", (child_id,)).fetchone()
        return int(row[0])

    def versions(self, connection: sqlite3.Connection, child_id: str) -> tuple[tuple[str, int], ...]:
        if not _has_table(connection, self.table):
            return ()
        return tuple(
            (str(identifier), int(revision))
            for identifier, revision in connection.execute(
                f"SELECT {self.key},revision FROM main.{self.table} WHERE child_id=? ORDER BY {self.key}",
                (child_id,),
            )
        )

    def erase(self, connection: sqlite3.Connection, child_id: str) -> None:
        for table in (self.operations, self.table):
            if _has_table(connection, table):
                connection.execute(f"DELETE FROM main.{table} WHERE child_id=?", (child_id,))

    def remains(self, connection: sqlite3.Connection, child_id: str) -> bool:
        return any(
            _has_table(connection, table)
            and connection.execute(f"SELECT 1 FROM main.{table} WHERE child_id=? LIMIT 1", (child_id,)).fetchone()
            is not None
            for table in (self.operations, self.table)
        )


FAMILY_OBSERVATIONS = ChildRecords(
    "product_family_observations", "observation_id", "product_family_observation_operations"
)
ASSESSMENTS = ChildRecords("product_assessments", "assessment_id", "product_assessment_operations")
