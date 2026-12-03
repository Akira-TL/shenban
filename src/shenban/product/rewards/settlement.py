import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from shenban.product.child_workspace.access import ActivityAuthority
from shenban.product.rewards.models import (
    Badge,
    BadgeMetric,
    BadgeProgress,
    CelebrationEvent,
    Level,
    TrainingReward,
    TrainingRewardStatus,
)
from shenban.product.rewards.policy import BadgeRule, LevelRule, RewardPolicy
from shenban.product.rewards.store import Posting, Totals, outbox, owned_items, post, totals

COMPLETIONS = """
FROM product_training_completions c
JOIN product_outbox e ON e.event_id=c.completion_event_id AND e.child_id=c.child_id AND (
    (e.event_type='training.completed' AND e.resource_id=c.training_session_id)
    OR (e.event_type='task.completed' AND e.resource_id=c.task_instance_id AND EXISTS (
        SELECT 1 FROM product_training_task_instances t
        WHERE t.task_instance_id=c.task_instance_id AND t.child_id=c.child_id AND t.status='completed'
          AND t.completion_event_id=c.completion_event_id AND t.revision=e.resource_version
    ))
)
JOIN product_training_sessions s ON s.training_session_id=c.training_session_id
  AND s.child_id=c.child_id AND s.status='completed'
"""
TRAINING_WINDOW = " WHERE c.child_id=? AND c.ended_at>=? AND c.ended_at<=? "
REWARD_SOURCE = """
LEFT JOIN product_reward_training_sources p ON p.completion_event_id=c.completion_event_id AND p.child_id=c.child_id
"""
EXPRESSIONS = """
SELECT r.occurred_at,json_extract(v.snapshot_json,'$.sceneId') AS scene
FROM product_expression_records r
JOIN product_expression_sessions s ON s.session_id=r.session_id AND s.child_id=r.child_id AND s.actor_id=r.created_by
JOIN product_expression_session_versions v ON v.session_id=s.session_id AND v.revision=1
WHERE r.child_id=? AND s.family_id=? AND s.guardian_id=? AND s.service_consent_id=? AND s.data_origin=?
  AND r.occurred_at>=? AND r.occurred_at<=?
  AND NOT EXISTS (SELECT 1 FROM product_expression_record_deletions d WHERE d.record_id=r.record_id)
  AND NOT EXISTS (SELECT 1 FROM product_data_deletion_expressions d WHERE d.record_id=r.record_id)
"""
BATCH_SIZE = 100


@dataclass(frozen=True)
class SettlementPolicies:
    active: RewardPolicy | None
    approved_training: dict[str, RewardPolicy]

    def for_training(self, recorded_version: str | None) -> RewardPolicy | None:
        if recorded_version is not None:
            return self.approved_training.get(recorded_version)
        return self.active


def pending_training(
    conn: sqlite3.Connection, child: str, policies: SettlementPolicies, now: datetime, limit: int
) -> list[sqlite3.Row]:
    active = policies.active
    versions = tuple(policies.approved_training)
    if active is None or not versions:
        return []
    placeholders = ",".join("?" for _ in versions)
    return conn.execute(
        "SELECT c.completion_event_id,c.completed_on,c.task_instance_id,s.content_version_id,p.rule_version_id "
        + COMPLETIONS
        + REWARD_SOURCE
        + "WHERE c.child_id=? AND c.ended_at<=? AND ("
        + f"(p.rule_version_id IN ({placeholders}) AND p.confirmed_at<=?) "
        + "OR (p.rule_version_id IS NULL AND ? AND c.ended_at>=?)) "
        + "AND NOT EXISTS (SELECT 1 FROM product_reward_processed_training done "
        "WHERE done.child_id=c.child_id AND done.source_event_id=c.completion_event_id) "
        "ORDER BY c.ended_at,c.completion_event_id LIMIT ?",
        (
            child,
            now.timestamp(),
            *versions,
            now.timestamp(),
            active.training is not None,
            active.valid_from.timestamp(),
            limit,
        ),
    ).fetchall()


def training_availability(policy: RewardPolicy | None, ended_at: datetime) -> TrainingRewardStatus:
    if policy is None or policy.training is None or not policy.valid_at(ended_at):
        return "unavailable"
    return "pending"


def training_reward(
    conn: sqlite3.Connection, child: str, event: UUID, policies: SettlementPolicies, now: datetime
) -> TrainingReward | None:
    source = conn.execute(
        "SELECT c.ended_at,p.rule_version_id,p.confirmed_at "
        + COMPLETIONS
        + REWARD_SOURCE
        + TRAINING_WINDOW
        + "AND c.completion_event_id=?",
        (child, -1e20, now.timestamp(), str(event)),
    ).fetchone()
    if source is None:
        return None
    entry = conn.execute(
        "SELECT entry_id,delta,growth_delta FROM product_reward_ledger "
        "WHERE child_id=? AND source_event_id=? AND kind='training'",
        (child, str(event)),
    ).fetchone()
    if entry is not None:
        return TrainingReward(
            completion_event_id=event,
            status="credited",
            ledger_entry_id=entry["entry_id"],
            stars=entry["delta"],
            growth=entry["growth_delta"],
        )
    processed = conn.execute(
        "SELECT outcome FROM product_reward_processed_training WHERE child_id=? AND source_event_id=?",
        (child, str(event)),
    ).fetchone()
    if processed is not None:
        return TrainingReward(completion_event_id=event, status=processed["outcome"])
    policy = policies.for_training(source["rule_version_id"])
    ended_at = datetime.fromtimestamp(source["ended_at"], UTC)
    status = training_availability(policy, ended_at)
    if source["confirmed_at"] is not None and source["confirmed_at"] > now.timestamp():
        status = "unavailable"
    return TrainingReward(completion_event_id=event, status=status)


def settle_training(conn: sqlite3.Connection, child: str, policies: SettlementPolicies, now: datetime) -> None:
    active = policies.active
    if active is None:
        return
    current = totals(conn, child)
    prior_growth = current.growth
    for row in pending_training(conn, child, policies, now, BATCH_SIZE):
        policy = policies.for_training(row["rule_version_id"])
        if policy is None or policy.training is None:
            continue
        rule = policy.training
        identifier = row["completion_event_id"]
        day = row["completed_on"]
        outcome = "ineligible"
        approved_content = any(str(identifier) == row["content_version_id"] for identifier in rule.content_version_ids)
        if approved_content and (row["task_instance_id"] or not rule.scheduled_only):
            count = conn.execute(
                "SELECT COUNT(*) FROM product_reward_ledger WHERE child_id=? AND activity_date=? AND kind='training'",
                (child, day),
            ).fetchone()[0]
            outcome = "daily_limit"
            if count < rule.max_awards_per_day:
                event = Posting(UUID(identifier), "training", rule.stars, rule.growth, day)
                current = post(conn, child, policy, event, current, now)
                outcome = "awarded"
        conn.execute(
            "INSERT INTO product_reward_processed_training "
            "(child_id,source_event_id,rule_version_id,outcome) VALUES (?,?,?,?)",
            (child, identifier, policy.version, outcome),
        )
    crossed = [rule for rule in active.levels if prior_growth < rule.minimum_growth <= current.growth]
    if crossed:
        celebration = add_celebration(conn, child, active, "level", str(crossed[-1].level), active.version, now)
        if celebration is not None and any(rule.unlock_item_ids for rule in crossed):
            owned = set(owned_items(conn, child))
            conn.executemany(
                "INSERT INTO product_reward_level_items (child_id,item_id,level,celebration_id) VALUES (?,?,?,?)",
                (
                    (child, item_id, rule.level, str(celebration))
                    for rule in crossed
                    for item_id in rule.unlock_item_ids
                    if item_id not in owned
                ),
            )


def longest_streak(days: set[date]) -> int:
    longest = current = 0
    previous: date | None = None
    for day in sorted(days):
        current = current + 1 if previous and day - previous == timedelta(days=1) else 1
        longest = max(longest, current)
        previous = day
    return longest


def badge_metrics(
    conn: sqlite3.Connection, scope: ActivityAuthority, policy: RewardPolicy, now: datetime
) -> dict[BadgeMetric, int]:
    if policy.badge_evidence_from is None:
        return {}
    start, end = policy.badge_evidence_from.timestamp(), now.timestamp()
    active_metrics = {condition.metric for badge in policy.badges for condition in badge.conditions}
    values: dict[BadgeMetric, int] = {}
    child = scope.activity
    zone = ZoneInfo(child.timezone)
    if active_metrics & {"training_completions", "training_streak_days", "distinct_training_contents"}:
        rows = conn.execute(
            "SELECT c.ended_at,s.content_version_id " + COMPLETIONS + TRAINING_WINDOW, (child.child_id, start, end)
        ).fetchall()
        values["training_completions"] = len(rows)
        values["training_streak_days"] = longest_streak(
            {datetime.fromtimestamp(row["ended_at"], zone).date() for row in rows}
        )
        values["distinct_training_contents"] = len({row["content_version_id"] for row in rows})
    if active_metrics & {"confirmed_expressions", "expression_streak_days", "distinct_expression_scenes"}:
        rows = conn.execute(
            EXPRESSIONS,
            (
                child.child_id,
                child.family_id,
                child.primary_guardian_id,
                scope.consent_id,
                child.data_origin,
                start,
                end,
            ),
        ).fetchall()
        values["confirmed_expressions"] = len(rows)
        values["expression_streak_days"] = longest_streak(
            {datetime.fromtimestamp(row["occurred_at"], zone).date() for row in rows}
        )
        values["distinct_expression_scenes"] = len({row["scene"] for row in rows if row["scene"]})
    return values


def conditions(badge: BadgeRule, values: dict[BadgeMetric, int]) -> tuple[BadgeProgress, ...]:
    return tuple(
        BadgeProgress(
            condition_id=rule.condition_id,
            label=rule.label,
            metric=rule.metric,
            current=values.get(rule.metric),
            target=rule.target,
        )
        for rule in badge.conditions
    )


def add_celebration(
    conn: sqlite3.Connection, child: str, policy: RewardPolicy, kind: str, resource: str, version: str, now: datetime
) -> UUID | None:
    identifier = uuid4()
    saved = conn.execute(
        "INSERT INTO product_reward_celebrations "
        "(celebration_id,child_id,kind,resource_id,rule_version_id,unlocked_at) "
        "VALUES (?,?,?,?,?,?) ON CONFLICT(child_id,kind,resource_id,rule_version_id) DO NOTHING",
        (str(identifier), child, kind, resource, version, now.timestamp()),
    )
    if not saved.rowcount:
        return None
    event = "rewards.badge_unlocked" if kind == "badge" else "rewards.level_reached"
    outbox(
        conn,
        child,
        identifier,
        event,
        1,
        now,
        CelebrationEvent(
            policy_version=policy.version,
            celebration_id=identifier,
        ),
    )
    return identifier


def settle_badges(conn: sqlite3.Connection, scope: ActivityAuthority, policy: RewardPolicy, now: datetime) -> None:
    values = badge_metrics(conn, scope, policy, now)
    child = scope.activity.child_id
    for badge in policy.badges:
        if not all(values[condition.metric] >= condition.target for condition in badge.conditions):
            continue
        celebration = add_celebration(conn, child, policy, "badge", badge.badge_id, badge.rule_version_id, now)
        if celebration is not None:
            conn.execute(
                "INSERT INTO product_reward_badges (child_id,badge_id,rule_version_id,definition_json,celebration_id) "
                "VALUES (?,?,?,?,?)",
                (child, badge.badge_id, badge.rule_version_id, badge.model_dump_json(), str(celebration)),
            )


def badge_views(
    conn: sqlite3.Connection, scope: ActivityAuthority, policy: RewardPolicy | None, now: datetime
) -> tuple[Badge, ...]:
    child = scope.activity.child_id
    rows = conn.execute(
        "SELECT b.*,c.unlocked_at,c.seen_at FROM product_reward_badges b JOIN product_reward_celebrations c "
        "ON c.child_id=b.child_id AND c.celebration_id=b.celebration_id "
        "WHERE b.child_id=? ORDER BY c.unlocked_at DESC,b.badge_id,b.rule_version_id",
        (child,),
    ).fetchall()
    earned = {(row["badge_id"], row["rule_version_id"]): row for row in rows}
    views: list[Badge] = []
    represented: set[tuple[str, str]] = set()
    if policy is not None:
        values = badge_metrics(conn, scope, policy, now)
        for badge in policy.badges:
            row = earned.get((badge.badge_id, badge.rule_version_id))
            views.append(badge_view(badge, conditions(badge, values), row, retired=False))
            represented.add((badge.badge_id, badge.rule_version_id))
    for row in rows:
        if (row["badge_id"], row["rule_version_id"]) not in represented:
            badge = BadgeRule.model_validate_json(row["definition_json"])
            views.append(badge_view(badge, conditions(badge, {}), row, retired=True))
    return tuple(views)


def badge_view(
    badge: BadgeRule, progress: tuple[BadgeProgress, ...], row: sqlite3.Row | None, *, retired: bool
) -> Badge:
    return Badge(
        badge_id=badge.badge_id,
        rule_version_id=badge.rule_version_id,
        name=badge.name,
        description=badge.description,
        category=badge.category,
        asset_id=badge.asset_id if not retired else None,
        conditions=progress,
        unlocked_at=datetime.fromtimestamp(row["unlocked_at"], UTC) if row else None,
        celebration_id=row["celebration_id"] if row and row["seen_at"] is None and not retired else None,
        retired=retired,
    )


def level_view(conn: sqlite3.Connection, child: str, policy: RewardPolicy | None, current: Totals) -> Level | None:
    if policy is None or not policy.levels:
        return None
    levels: tuple[LevelRule, ...] = policy.levels
    index = max(index for index, level in enumerate(levels) if level.minimum_growth <= current.growth)
    level = levels[index]
    following = levels[index + 1] if index + 1 < len(levels) else None
    celebration = conn.execute(
        "SELECT celebration_id,seen_at FROM product_reward_celebrations "
        "WHERE child_id=? AND kind='level' AND resource_id=? AND rule_version_id=?",
        (child, str(level.level), policy.version),
    ).fetchone()
    unlocked_items: tuple[str, ...] = ()
    if celebration is not None:
        unlocked_items = tuple(
            row[0]
            for row in conn.execute(
                "SELECT item_id FROM product_reward_level_items WHERE child_id=? AND celebration_id=? "
                "ORDER BY level,item_id",
                (child, celebration["celebration_id"]),
            )
        )
    return Level(
        level=level.level,
        name=level.name,
        growth=current.growth,
        minimum_growth=level.minimum_growth,
        next_growth=following.minimum_growth if following else None,
        celebration_id=celebration["celebration_id"] if celebration and celebration["seen_at"] is None else None,
        unlocked_item_ids=unlocked_items,
    )
