import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, cast
from uuid import UUID

from shenban.product.devices.authority import AuthorityIdentity
from shenban.product.devices.models import Candidate, PairingView, Platform, ScanView
from shenban.product.devices.store import busy, mismatch, missing
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest

DiscoveryKind = Literal["scan", "pair"]


@dataclass(frozen=True)
class Discovery:
    id: UUID
    scope: str
    session_id: str
    kind: DiscoveryKind
    child_id: UUID
    platform: Platform
    revision: int
    stopped: bool
    parent_id: UUID | None
    created_at: datetime
    view_json: str
    candidate: Candidate | None
    request_digest: str
    binding_digest: str | None

    def scan(self) -> ScanView:
        return ScanView.model_validate_json(self.view_json)

    def pair(self) -> PairingView:
        return PairingView.model_validate_json(self.view_json)


def _read(row: sqlite3.Row) -> Discovery:
    return Discovery(
        id=UUID(row["discovery_id"]),
        scope=row["authority_digest"],
        session_id=row["session_id"],
        kind=cast(DiscoveryKind, row["kind"]),
        child_id=UUID(row["child_id"]),
        platform=cast(Platform, row["platform"]),
        revision=row["revision"],
        stopped=bool(row["stopped"]),
        parent_id=UUID(row["parent_id"]) if row["parent_id"] is not None else None,
        created_at=datetime.fromtimestamp(row["created_at"], UTC),
        view_json=row["view_json"],
        candidate=Candidate.model_validate_json(row["candidate_json"]) if row["candidate_json"] else None,
        request_digest=row["request_digest"],
        binding_digest=row["binding_digest"],
    )


def discovery(conn: sqlite3.Connection, discovery_id: UUID, kind: DiscoveryKind) -> Discovery:
    row = conn.execute(
        "SELECT * FROM product_device_discovery WHERE discovery_id = ? AND kind = ?", (str(discovery_id), kind)
    ).fetchone()
    if row is None:
        raise missing()
    return _read(row)


def scoped(value: Discovery, session: ActiveSession, authority: AuthorityIdentity) -> None:
    if value.session_id != session.session_id or value.scope != secret_digest(authority.model_dump_json()):
        raise missing()


def find_discovery(
    conn: sqlite3.Connection,
    session: ActiveSession,
    authority: AuthorityIdentity,
    *,
    kind: DiscoveryKind,
    scope: UUID,
    key_digest: str,
    request_digest: str,
) -> Discovery | None:
    row = conn.execute(
        "SELECT * FROM product_device_discovery WHERE actor_id = ? AND kind = ? AND scope_id = ? AND key_digest = ?",
        (authority.actor_id, kind, str(scope), key_digest),
    ).fetchone()
    if row is None:
        return None
    value = _read(row)
    scoped(value, session, authority)
    if value.request_digest != request_digest:
        raise mismatch()
    return value


def save_discovery(
    conn: sqlite3.Connection,
    session: ActiveSession,
    authority: AuthorityIdentity,
    view: ScanView | PairingView,
    platform: Platform,
    now: datetime,
    key_digest: str,
    request_digest: str,
    *,
    parent_id: UUID | None = None,
    candidate: Candidate | None = None,
) -> Discovery:
    kind: DiscoveryKind = "scan" if isinstance(view, ScanView) else "pair"
    discovery_id = view.scan_id if isinstance(view, ScanView) else view.pairing_id
    conn.execute(
        "INSERT INTO product_device_discovery (discovery_id, kind, child_id, actor_id, session_id, authority_digest, "
        "parent_id, scope_id, key_digest, request_digest, platform, created_at, view_json, candidate_json) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            str(discovery_id),
            kind,
            str(authority.child_id),
            authority.actor_id,
            session.session_id,
            secret_digest(authority.model_dump_json()),
            str(parent_id) if parent_id is not None else None,
            str(parent_id or authority.child_id),
            key_digest,
            request_digest,
            platform,
            now.timestamp(),
            view.model_dump_json(by_alias=True),
            candidate.model_dump_json(by_alias=True) if candidate is not None else None,
        ),
    )
    return discovery(conn, discovery_id, kind)


def update_discovery(
    conn: sqlite3.Connection,
    before: Discovery,
    view: ScanView | PairingView,
    *,
    stop: bool = False,
) -> Discovery:
    conn.execute(
        "UPDATE product_device_discovery SET view_json = ?, stopped = ?, revision = revision + 1 "
        "WHERE discovery_id = ? AND revision = ?",
        (view.model_dump_json(by_alias=True), int(before.stopped or stop), str(before.id), before.revision),
    )
    return discovery(conn, before.id, before.kind)


def pending_pair(conn: sqlite3.Connection, scan_id: UUID, now: datetime) -> None:
    rows = conn.execute(
        "SELECT p.* FROM product_device_discovery p "
        "LEFT JOIN product_device_binding_claims c ON c.pairing_id = p.discovery_id "
        "WHERE p.parent_id = ? AND p.kind = 'pair' AND p.stopped = 0 "
        "AND json_extract(p.view_json,'$.status') IN ('waiting','unknown','confirmed') AND c.pairing_id IS NULL",
        (str(scan_id),),
    ).fetchall()
    for row in rows:
        value = _read(row)
        pair = value.pair()
        if now < pair.expires_at:
            raise busy()
        update_discovery(conn, value, pair.model_copy(update={"status": "expired", "physical_confirmation_at": None}))
    row = conn.execute(
        "SELECT 1 FROM product_device_binding_claims c "
        "JOIN product_device_discovery p ON c.pairing_id = p.discovery_id "
        "WHERE p.parent_id = ?",
        (str(scan_id),),
    ).fetchone()
    if row is not None:
        raise busy()


@dataclass(frozen=True)
class BindingClaim:
    pairing_id: UUID
    binding_id: UUID
    key_digest: str
    request_digest: str


def binding_claim(conn: sqlite3.Connection, device_id: UUID) -> BindingClaim | None:
    row = conn.execute("SELECT * FROM product_device_binding_claims WHERE device_id = ?", (str(device_id),)).fetchone()
    if row is None:
        return None
    return BindingClaim(UUID(row["pairing_id"]), UUID(row["binding_id"]), row["key_digest"], row["request_digest"])
