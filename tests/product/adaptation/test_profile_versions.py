import sqlite3
import unittest
from uuid import UUID

from shenban.product.recognition_profiles.versions import initialize, register


class ProfileVersionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.connection = sqlite3.connect(":memory:")
        self.addCleanup(self.connection.close)
        self.connection.executescript(
            "CREATE TABLE product_children (child_id TEXT PRIMARY KEY);"
            "CREATE TABLE product_recognition_candidates ("
            " profile_id TEXT PRIMARY KEY, job_id TEXT, child_id TEXT, consent_id TEXT, created_at REAL);"
            "CREATE TABLE product_adaptation_jobs ("
            " sequence INTEGER PRIMARY KEY, job_id TEXT, result_ref TEXT, child_id TEXT, consent_id TEXT, status TEXT);"
        )
        self.connection.execute("PRAGMA foreign_keys=ON")

    def candidate(self, sequence: int, child: UUID, profile: UUID, *, status: str = "succeeded") -> None:
        job = str(UUID(int=sequence + 100))
        self.connection.execute("INSERT OR IGNORE INTO product_children VALUES (?)", (str(child),))
        self.connection.execute(
            "INSERT INTO product_adaptation_jobs VALUES (?,?,?,?,?,?)",
            (sequence, job, str(profile), str(child), "consent", status),
        )
        self.connection.execute(
            "INSERT INTO product_recognition_candidates VALUES (?,?,?,?,?)",
            (str(profile), job, str(child), "consent", 1),
        )

    def registered(self) -> list[tuple[str, str, int]]:
        return self.connection.execute(
            "SELECT profile_id,child_id,version FROM product_recognition_profile_versions ORDER BY child_id,version"
        ).fetchall()

    def test_existing_verified_candidates_keep_per_child_order_across_reopen(self) -> None:
        child, sibling = UUID(int=1), UUID(int=2)
        older, later, other, unfinished = (UUID(int=number) for number in (11, 12, 21, 22))
        with self.connection:
            self.candidate(1, child, older)
            self.candidate(2, sibling, other)
            self.candidate(3, child, later)
            self.candidate(4, sibling, unfinished, status="running")
        expected = [(str(older), str(child), 1), (str(later), str(child), 2), (str(other), str(sibling), 1)]
        for _ in range(2):
            with self.connection:
                initialize(self.connection)
            self.assertEqual(self.registered(), expected)
        new = UUID(int=13)
        with self.connection:
            self.candidate(5, child, new)
            register(self.connection, new)
        self.assertEqual(self.registered(), [*expected[:2], (str(new), str(child), 3), expected[2]])

    def test_new_version_and_candidate_roll_back_together(self) -> None:
        child, profile = UUID(int=1), UUID(int=11)
        with self.connection:
            initialize(self.connection)
        self.connection.execute("BEGIN IMMEDIATE")
        self.candidate(1, child, profile)
        register(self.connection, profile)
        self.connection.rollback()
        self.assertEqual(self.registered(), [])
        self.assertIsNone(self.connection.execute("SELECT profile_id FROM product_recognition_candidates").fetchone())

    def test_deleted_latest_version_does_not_reuse_its_number(self) -> None:
        child = UUID(int=1)
        first, second, after = (UUID(int=value) for value in (11, 12, 13))
        with self.connection:
            initialize(self.connection)
            self.candidate(1, child, first)
            register(self.connection, first)
            self.candidate(2, child, second)
            register(self.connection, second)
            self.connection.execute(
                "DELETE FROM product_recognition_profile_versions WHERE profile_id=?", (str(second),)
            )
            self.connection.execute("DELETE FROM product_recognition_candidates WHERE profile_id=?", (str(second),))
        with self.connection:
            initialize(self.connection)
            self.candidate(3, child, after)
            register(self.connection, after)
        self.assertEqual(self.registered(), [(str(first), str(child), 1), (str(after), str(child), 3)])
