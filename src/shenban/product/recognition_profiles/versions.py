import sqlite3
from uuid import UUID

SCHEMA = """
CREATE TABLE IF NOT EXISTS product_recognition_profile_versions (
    profile_id TEXT PRIMARY KEY REFERENCES product_recognition_candidates(profile_id),
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    version INTEGER NOT NULL CHECK(version > 0),
    UNIQUE(child_id, version)
)
"""

REGISTER_EXISTING = """
WITH pending AS (
    SELECT c.profile_id, c.child_id,
        COALESCE((SELECT MAX(v.version) FROM product_recognition_profile_versions v WHERE v.child_id=c.child_id), 0)
        + ROW_NUMBER() OVER (PARTITION BY c.child_id ORDER BY c.created_at, j.sequence) AS version
    FROM product_recognition_candidates c
    JOIN product_adaptation_jobs j ON j.job_id=c.job_id
        AND j.child_id=c.child_id AND j.consent_id=c.consent_id AND j.result_ref=c.profile_id AND j.status='succeeded'
    WHERE NOT EXISTS (SELECT 1 FROM product_recognition_profile_versions v WHERE v.profile_id=c.profile_id)
)
INSERT INTO product_recognition_profile_versions (profile_id, child_id, version)
SELECT profile_id, child_id, version FROM pending
"""


def initialize(connection: sqlite3.Connection) -> None:
    connection.execute("BEGIN IMMEDIATE")
    connection.execute(SCHEMA)
    connection.execute(REGISTER_EXISTING)


def register(connection: sqlite3.Connection, profile: UUID) -> None:
    added = connection.execute(
        "INSERT INTO product_recognition_profile_versions (profile_id, child_id, version) "
        "SELECT c.profile_id, c.child_id, 1 + COALESCE(MAX(v.version), 0) "
        "FROM product_recognition_candidates c "
        "LEFT JOIN product_recognition_profile_versions v ON v.child_id=c.child_id "
        "WHERE c.profile_id=? GROUP BY c.profile_id, c.child_id",
        (str(profile),),
    )
    if added.rowcount != 1:
        raise sqlite3.IntegrityError("通过验证的档案版本没有可核对的候选记录")
