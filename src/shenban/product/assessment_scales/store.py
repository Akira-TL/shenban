import sqlite3
from typing import NamedTuple

from pydantic import ValidationError

from shenban.product.assessment_scales.models import ScaleApproval
from shenban.product.database import ProductSettings, connect
from shenban.product.errors import ProductError
from shenban.product.grants.models import DataOrigin

SCHEMA = """
CREATE TABLE IF NOT EXISTS assessment_scale_versions (
    version_id TEXT NOT NULL PRIMARY KEY,
    scale_id TEXT NOT NULL,
    version INTEGER NOT NULL CHECK(version > 0),
    origin TEXT NOT NULL CHECK(origin IN ('real','synthetic')),
    published_at REAL NOT NULL,
    approval_document BLOB NOT NULL CHECK(typeof(approval_document) = 'blob' AND length(approval_document) > 0),
    UNIQUE(scale_id, version)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS assessment_scale_versions_origin ON assessment_scale_versions (origin, scale_id, version);
CREATE TABLE IF NOT EXISTS assessment_scale_withdrawals (
    version_id TEXT NOT NULL PRIMARY KEY REFERENCES assessment_scale_versions(version_id),
    actor_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    withdrawn_at REAL NOT NULL
) WITHOUT ROWID;
CREATE TRIGGER IF NOT EXISTS assessment_scale_versions_no_replace
BEFORE INSERT ON assessment_scale_versions
WHEN EXISTS (
    SELECT 1 FROM assessment_scale_versions
    WHERE version_id = NEW.version_id OR (scale_id = NEW.scale_id AND version = NEW.version)
)
BEGIN SELECT RAISE(ABORT, 'immutable assessment scale version'); END;
CREATE TRIGGER IF NOT EXISTS assessment_scale_withdrawals_no_replace
BEFORE INSERT ON assessment_scale_withdrawals
WHEN EXISTS (SELECT 1 FROM assessment_scale_withdrawals WHERE version_id = NEW.version_id)
BEGIN SELECT RAISE(ABORT, 'immutable assessment scale withdrawal'); END;
"""

SELECT_VERSIONS = (
    "SELECT v.version_id,v.scale_id,v.version,v.origin,v.published_at,v.approval_document,w.withdrawn_at "
    "FROM assessment_scale_versions v LEFT JOIN assessment_scale_withdrawals w USING(version_id) "
)


class StoredScale(NamedTuple):
    version_id: str
    scale_id: str
    version: int
    origin: DataOrigin
    published_at: float
    document: bytes
    withdrawn_at: float | None

    def approval(self) -> ScaleApproval:
        try:
            approval = ScaleApproval.model_validate_json(self.document)
        except ValidationError:
            raise invalid_approval() from None

        snapshot = approval.scale.snapshot
        identities = (
            str(snapshot.scale_version_id),
            str(snapshot.scale_id),
            snapshot.version,
            approval.scale.data_origin,
        )
        if identities != (self.version_id, self.scale_id, self.version, self.origin):
            raise invalid_approval()
        if not approval.reviewed_at.timestamp() <= self.published_at < approval.expires_at.timestamp():
            raise invalid_approval()
        return approval


def invalid_approval() -> ProductError:
    return ProductError(503, "SERVICE_UNAVAILABLE", "无法核对量表与已保存的审核记录")


def initialize(settings: ProductSettings) -> None:
    with connect(settings) as conn:
        conn.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
        for table in ("assessment_scale_versions", "assessment_scale_withdrawals"):
            for action in ("UPDATE", "DELETE"):
                conn.execute(
                    f"CREATE TRIGGER IF NOT EXISTS {table}_no_{action} BEFORE {action} ON {table} "
                    "BEGIN SELECT RAISE(ABORT, 'immutable assessment scale record'); END"
                )


def read_versions(conn: sqlite3.Connection, clause: str, params: tuple[str | int, ...]) -> tuple[StoredScale, ...]:
    try:
        return tuple(StoredScale(*row) for row in conn.execute(SELECT_VERSIONS + clause, params))
    except sqlite3.Error:
        raise ProductError(503, "SERVICE_UNAVAILABLE", "量表目录暂时无法读取", retryable=True) from None
