import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from pydantic import TypeAdapter

from shenban.product.database import ProductSettings, connect
from shenban.product.errors import ApiModel, ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest
from shenban.product.rewards.models import Code, EntryEvent, LedgerEntry, Outfit, OutfitUpdate
from shenban.product.rewards.policy import RewardPolicy

SLOTS = TypeAdapter(dict[Code, Code])


@dataclass(frozen=True)
class Totals:
    balance: int = 0
    growth: int = 0
    revision: int = 0


@dataclass(frozen=True)
class Posting:
    event_id: UUID
    kind: Literal["training", "exchange"]
    stars: int
    growth: int = 0
    activity_date: str | None = None


@contextmanager
def transaction(settings: ProductSettings, *, write: bool = False) -> Iterator[sqlite3.Connection]:
    try:
        with connect(settings) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield conn
    except (sqlite3.Error, OSError, ValueError):
        raise ProductError(503, "SERVICE_UNAVAILABLE", "暂时无法核对伙伴的成长记录", retryable=True) from None


def available_policy(conn: sqlite3.Connection, policy: RewardPolicy | None) -> RewardPolicy | None:
    if policy is None:
        return None
    row = conn.execute("SELECT policy_json FROM product_reward_policies WHERE version=?", (policy.version,)).fetchone()
    if row is not None and row["policy_json"] != policy.model_dump_json():
        try:
            stored_policy = RewardPolicy.model_validate_json(row["policy_json"])
        except ValueError:
            return None
        if stored_policy != policy:
            return None
    for badge in policy.badges:
        stored = conn.execute(
            "SELECT definition_json FROM product_reward_badge_rules WHERE badge_id=? AND rule_version_id=?",
            (badge.badge_id, badge.rule_version_id),
        ).fetchone()
        if stored is not None and stored["definition_json"] != badge.model_dump_json():
            return None
    return policy


def open_account(conn: sqlite3.Connection, child: str, policy: RewardPolicy) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO product_reward_policies(version,policy_json) VALUES (?,?)",
        (policy.version, policy.model_dump_json()),
    )
    conn.executemany(
        "INSERT OR IGNORE INTO product_reward_badge_rules(badge_id,rule_version_id,definition_json) VALUES (?,?,?)",
        ((badge.badge_id, badge.rule_version_id, badge.model_dump_json()) for badge in policy.badges),
    )
    conn.execute("INSERT OR IGNORE INTO product_reward_accounts(child_id) VALUES (?)", (child,))


def record_training_source(
    conn: sqlite3.Connection, child: str, event: UUID, policy: RewardPolicy, confirmed_at: datetime
) -> None:
    open_account(conn, child, policy)
    conn.execute(
        "INSERT INTO product_reward_training_sources (completion_event_id,child_id,rule_version_id,confirmed_at) "
        "VALUES (?,?,?,?)",
        (str(event), child, policy.version, confirmed_at.timestamp()),
    )


def totals(conn: sqlite3.Connection, child: str) -> Totals:
    row = conn.execute(
        "SELECT balance_after,growth_after,revision FROM product_reward_ledger "
        "WHERE child_id=? ORDER BY revision DESC LIMIT 1",
        (child,),
    ).fetchone()
    return Totals(*row) if row is not None else Totals()


def outbox(
    conn: sqlite3.Connection, child: str, identifier: UUID, event: str, revision: int, now: datetime, body: ApiModel
) -> None:
    conn.execute(
        "INSERT INTO product_outbox "
        "(event_id,event_type,resource_id,child_id,resource_version,occurred_at,payload_json) "
        "VALUES (?,?,?,?,?,?,?)",
        (str(uuid4()), event, str(identifier), child, revision, now.timestamp(), body.model_dump_json(by_alias=True)),
    )


def post(
    conn: sqlite3.Connection, child: str, policy: RewardPolicy, posting: Posting, current: Totals, now: datetime
) -> Totals:
    updated = Totals(current.balance + posting.stars, current.growth + posting.growth, current.revision + 1)
    if not (0 <= updated.balance < 2**53 and 0 <= updated.growth < 2**53):
        raise ProductError(409, "STATE_TRANSITION_INVALID", "当前账本无法计入这笔星星或成长值")
    entry = uuid4()
    conn.execute(
        "INSERT INTO product_reward_ledger (entry_id,child_id,revision,source_event_id,rule_version_id,kind,delta,"
        "balance_after,growth_delta,growth_after,activity_date,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            str(entry),
            child,
            updated.revision,
            str(posting.event_id),
            policy.version,
            posting.kind,
            posting.stars,
            updated.balance,
            posting.growth,
            updated.growth,
            posting.activity_date,
            now.timestamp(),
        ),
    )
    if posting.kind == "training":
        outbox(
            conn,
            child,
            entry,
            "rewards.training_credited",
            updated.revision,
            now,
            EntryEvent(entry_id=entry, balance_revision=updated.revision),
        )
    return updated


def ledger(
    conn: sqlite3.Connection, child: str, cursor: UUID | None, limit: int
) -> tuple[tuple[LedgerEntry, ...], str | None]:
    ceiling = 2**63 - 1
    if cursor is not None:
        previous = conn.execute(
            "SELECT revision FROM product_reward_ledger WHERE child_id=? AND entry_id=?", (child, str(cursor))
        ).fetchone()
        if previous is None:
            raise ProductError(422, "VALIDATION_FAILED", "账本翻页位置无效")
        ceiling = previous["revision"]
    rows = conn.execute(
        "SELECT entry_id,source_event_id,rule_version_id,kind,delta,balance_after,growth_delta,created_at "
        "FROM product_reward_ledger WHERE child_id=? AND revision<? ORDER BY revision DESC LIMIT ?",
        (child, ceiling, limit + 1),
    ).fetchall()
    entries = tuple(
        LedgerEntry(
            entry_id=row["entry_id"],
            source_event_id=row["source_event_id"],
            rule_version_id=row["rule_version_id"],
            kind=row["kind"],
            delta=row["delta"],
            balance_after=row["balance_after"],
            growth_delta=row["growth_delta"],
            created_at=datetime.fromtimestamp(row["created_at"], UTC),
        )
        for row in rows[:limit]
    )
    return entries, str(entries[-1].entry_id) if len(rows) > limit else None


def owned_items(conn: sqlite3.Connection, child: str) -> tuple[str, ...]:
    return tuple(
        row[0]
        for row in conn.execute(
            "SELECT item_id FROM product_reward_entitlements WHERE child_id=? UNION "
            "SELECT item_id FROM product_reward_level_items WHERE child_id=? ORDER BY item_id",
            (child, child),
        )
    )


def outfit(conn: sqlite3.Connection, child: str) -> Outfit:
    row = conn.execute("SELECT slots_json,revision FROM product_reward_outfits WHERE child_id=?", (child,)).fetchone()
    if row is None:
        return Outfit(slots={}, revision=0)
    return Outfit(slots=SLOTS.validate_json(row["slots_json"]), revision=row["revision"])


def replay[Receipt: ApiModel](
    conn: sqlite3.Connection,
    session: ActiveSession,
    child: str,
    action: str,
    key: UUID | None,
    body: ApiModel,
    model: type[Receipt],
) -> Receipt | None:
    if key is None:
        return None
    row = conn.execute(
        "SELECT child_id,request_digest,result_json FROM product_reward_operations "
        "WHERE actor_id=? AND action=? AND operation_id=?",
        (session.identity.user_id, action, str(key)),
    ).fetchone()
    if row is None:
        return None
    if row["child_id"] != child or row["request_digest"] != request_digest(body):
        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "这个操作编号已用于其他请求")
    return model.model_validate_json(row["result_json"])


def remember(
    conn: sqlite3.Connection,
    session: ActiveSession,
    child: str,
    action: str,
    key: UUID | None,
    body: ApiModel,
    result: ApiModel,
) -> None:
    if key is not None:
        conn.execute(
            "INSERT INTO product_reward_operations "
            "(child_id,actor_id,action,operation_id,request_digest,result_json) VALUES (?,?,?,?,?,?)",
            (
                child,
                session.identity.user_id,
                action,
                str(key),
                request_digest(body),
                result.model_dump_json(),
            ),
        )


def request_digest(body: ApiModel) -> str:
    if isinstance(body, OutfitUpdate):
        ordered = dict(sorted(body.slots.items()))
        body = body.model_copy(update={"slots": ordered})
    return secret_digest(body.model_dump_json())
