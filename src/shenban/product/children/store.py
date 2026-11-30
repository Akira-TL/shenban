import sqlite3
import unicodedata
from uuid import UUID

from shenban.product.children.age import age_in_timezone
from shenban.product.children.models import ChildView, ConsentView
from shenban.product.children.paging import ChildCursor, ChildPage, decode_cursor
from shenban.product.children.schema import migrate_relations
from shenban.product.consents.current import effective_consents
from shenban.product.database import Clock, ProductSettings, connect, utc_now
from shenban.product.errors import ProductError

SCHEMA = """
CREATE TABLE IF NOT EXISTS product_families (
    family_id TEXT PRIMARY KEY,
    primary_guardian_id TEXT NOT NULL REFERENCES identity_users(user_id),
    timezone TEXT NOT NULL,
    created_at REAL NOT NULL,
    UNIQUE(primary_guardian_id)
);
CREATE TABLE IF NOT EXISTS product_children (
    child_id TEXT PRIMARY KEY,
    owner_family_id TEXT NOT NULL REFERENCES product_families(family_id),
    nickname TEXT NOT NULL,
    birth_date TEXT,
    age_years INTEGER,
    gender TEXT NOT NULL CHECK(gender IN ('boy', 'girl', 'undisclosed')),
    avatar_asset_id TEXT,
    status TEXT NOT NULL CHECK(status IN ('active', 'archived')),
    revision INTEGER NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    created_by TEXT NOT NULL REFERENCES identity_users(user_id),
    data_origin TEXT NOT NULL CHECK(data_origin IN ('synthetic', 'real'))
);
CREATE TABLE IF NOT EXISTS guardian_children (
    relationship_id TEXT PRIMARY KEY,
    guardian_id TEXT NOT NULL REFERENCES identity_users(user_id),
    child_id TEXT NOT NULL REFERENCES product_children(child_id),
    role TEXT NOT NULL CHECK(role IN ('primary', 'co_guardian')),
    status TEXT NOT NULL CHECK(status IN ('pending', 'verified', 'revoked')),
    verification_ref TEXT NOT NULL,
    verified_at REAL,
    revision INTEGER NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    created_by TEXT NOT NULL REFERENCES identity_users(user_id),
    UNIQUE(guardian_id, child_id)
);
"""


class ChildStore:
    def __init__(self, settings: ProductSettings, clock: Clock = utc_now) -> None:
        self.settings = settings
        self.clock = clock
        with connect(settings) as connection:
            connection.executescript(SCHEMA)
            migrate_relations(connection)

    def list(self, guardian_id: str, *, query: str = "", limit: int = 20, cursor: str | None = None) -> ChildPage:
        query = unicodedata.normalize("NFC", query.strip())
        position = decode_cursor(cursor, guardian_id, query)
        timestamp = position.created_at.timestamp() if position else None
        child_id = str(position.child_id) if position else None
        with connect(self.settings) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                "SELECT c.* FROM product_children c JOIN guardian_children g ON g.child_id = c.child_id "
                "WHERE g.guardian_id = ? AND g.status = 'verified' AND c.status = 'active' "
                "AND g.archived_at IS NULL AND g.verified_at IS NOT NULL AND g.verified_at <= ? "
                "AND (? OR c.data_origin = 'real') AND (instr(c.nickname, ?) > 0 "
                "OR instr(lower(c.child_id), lower(?)) > 0) "
                "AND (? IS NULL OR c.created_at < ? OR (c.created_at = ? AND c.child_id < ?)) "
                "ORDER BY c.created_at DESC, c.child_id DESC LIMIT ?",
                (
                    guardian_id,
                    self.clock().timestamp(),
                    self.settings.allow_synthetic_data,
                    query,
                    query,
                    timestamp,
                    timestamp,
                    timestamp,
                    child_id,
                    limit + 1,
                ),
            ).fetchall()
        children = self.project(guardian_id, tuple(ChildView.model_validate(dict(row)) for row in rows[:limit]))
        next_cursor = None
        if len(rows) > limit and children:
            last = children[-1]
            next_cursor = ChildCursor(
                guardian_id=UUID(guardian_id), query=query, created_at=last.created_at, child_id=UUID(last.child_id)
            ).encode()
        return ChildPage(children=children, next_cursor=next_cursor)

    def project(self, guardian_id: str, children: tuple[ChildView, ...]) -> tuple[ChildView, ...]:
        if not children:
            return ()
        family_ids = tuple({child.owner_family_id for child in children})
        placeholders = ",".join("?" for _ in family_ids)
        with connect(self.settings) as connection:
            granted = {value.child_id for value in effective_consents(connection, guardian_id, "service", self.clock())}
            families = connection.execute(
                f"SELECT family_id, timezone FROM product_families WHERE family_id IN ({placeholders})",
                family_ids,
            )
            timezones = {str(row[0]): str(row[1]) for row in families}
        result = []
        for child in children:
            capabilities: tuple[str, ...] = (
                ("expression.text", "expression.phrase") if child.child_id in granted else ()
            )
            if capabilities and child.data_origin == "synthetic":
                capabilities += ("research.example",)
            age = child.age_years
            if child.birth_date is not None:
                age = age_in_timezone(child.birth_date, self.clock(), timezones[child.owner_family_id])
            result.append(child.model_copy(update={"capabilities": capabilities, "age_years": age}))
        return tuple(result)

    def guardian_ids(self, guardian_id: str) -> tuple[str, ...]:
        with connect(self.settings) as connection:
            rows = connection.execute(
                "SELECT c.child_id FROM product_children c JOIN guardian_children g ON g.child_id = c.child_id "
                "WHERE g.guardian_id = ? AND g.status = 'verified' AND c.status = 'active' "
                "AND g.archived_at IS NULL AND g.verified_at IS NOT NULL AND g.verified_at <= ? "
                "AND (? OR c.data_origin = 'real') ORDER BY c.child_id",
                (guardian_id, self.clock().timestamp(), self.settings.allow_synthetic_data),
            )
            return tuple(str(row[0]) for row in rows)

    def get(self, guardian_id: str, child_id: str) -> ChildView:
        with connect(self.settings) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                "SELECT c.* FROM product_children c JOIN guardian_children g ON g.child_id = c.child_id "
                "WHERE g.guardian_id = ? AND g.status = 'verified' AND c.child_id = ? AND c.status = 'active' "
                "AND g.archived_at IS NULL AND g.verified_at IS NOT NULL AND g.verified_at <= ? "
                "AND (? OR c.data_origin = 'real')",
                (guardian_id, child_id, self.clock().timestamp(), self.settings.allow_synthetic_data),
            ).fetchone()
        if row is None:
            raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可访问的儿童档案")
        return self.project(guardian_id, (ChildView.model_validate(dict(row)),))[0]

    def consents(self, guardian_id: str, child_id: str, *, include_history: bool = False) -> tuple[ConsentView, ...]:
        self.get(guardian_id, child_id)
        with connect(self.settings) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                "SELECT p.* FROM product_consents p WHERE p.guardian_id = ? AND p.child_id = ? "
                "AND (? OR EXISTS (SELECT 1 FROM product_consent_current selected "
                "WHERE selected.guardian_id = p.guardian_id AND selected.child_id = p.child_id "
                "AND selected.purpose = p.purpose AND selected.consent_id = p.consent_id)) "
                "ORDER BY p.purpose, p.created_at DESC, p.consent_id DESC",
                (guardian_id, child_id, include_history),
            )
            return tuple(ConsentView.model_validate(dict(row)) for row in rows)
