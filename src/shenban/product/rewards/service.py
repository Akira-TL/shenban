import sqlite3
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from shenban.product.access import ProductAccess
from shenban.product.audit_schema import AuditDiff
from shenban.product.child_workspace.access import ActivityAuthority, ChildActivity, bound_authority
from shenban.product.deletion_requests.whole_child import require_open
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.rewards import store
from shenban.product.rewards.assets import MediaType, read_asset
from shenban.product.rewards.catalog import catalog, quote_for, slot_available, verify_outfit
from shenban.product.rewards.models import (
    CelebrationClaim,
    CelebrationReceipt,
    ExchangeReceipt,
    ExchangeRequest,
    Outfit,
    OutfitUpdate,
    TrainingReward,
)
from shenban.product.rewards.models import Rewards as RewardView
from shenban.product.rewards.policy import RewardPolicy, active_policy, configured_policies
from shenban.product.rewards.settlement import (
    SettlementPolicies,
    badge_views,
    level_view,
    pending_training,
    settle_badges,
    settle_training,
    training_reward,
)


def policy_required(policy: RewardPolicy | None) -> RewardPolicy:
    if policy is None:
        raise ProductError(503, "REWARD_POLICY_UNAVAILABLE", "奖励规则暂未开放")
    return policy


def price_changed() -> ProductError:
    return ProductError(409, "PRICE_CHANGED", "价格或兑换状态有变化，请重新确认")


def matched(expected: int, current: int, message: str) -> None:
    if expected != current:
        raise ProductError(409, "REVISION_CONFLICT", message, current_revision=current)


def audit(
    conn: sqlite3.Connection,
    scope: ActivityAuthority,
    request_id: str,
    resource: str,
    action: str,
    now: datetime,
    changed: AuditDiff,
) -> None:
    conn.execute(
        "INSERT INTO product_audit_events (audit_id,actor_id,child_id,resource_type,resource_id,action,diff,"
        "purpose,request_id,server_time,result) VALUES (?,?,?,'rewards',?,?,?,'service',?,?,'success')",
        (
            str(uuid4()),
            scope.activity.actor_id,
            scope.activity.child_id,
            resource,
            action,
            changed.model_dump_json(by_alias=True),
            request_id,
            now.timestamp(),
        ),
    )


class Rewards:
    def __init__(self, access: ProductAccess, approvals: Path | None, assets: Path | None) -> None:
        self.access = access
        self.approvals = approvals
        self.assets = assets

    def context(
        self, conn: sqlite3.Connection, session: ActiveSession, child: str, now: datetime
    ) -> tuple[ActivityAuthority, RewardPolicy | None]:
        authority = self.authority(conn, session, child, now)
        return authority, self.approved_policy(conn, authority.activity, now)

    def authority(
        self, conn: sqlite3.Connection, session: ActiveSession, child: str, now: datetime
    ) -> ActivityAuthority:
        identity = self.access.identities.current_identity(conn, session, now)
        authority = bound_authority(conn, self.access.settings, self.access.identities, session, identity, child, now)
        require_open(conn, child)
        return authority

    def approved_policy(self, conn: sqlite3.Connection, child: ChildActivity, now: datetime) -> RewardPolicy | None:
        return store.available_policy(conn, active_policy(configured_policies(self.approvals, child.data_origin), now))

    def settlement_policies(self, conn: sqlite3.Connection, child: ChildActivity, now: datetime) -> SettlementPolicies:
        policies = configured_policies(self.approvals, child.data_origin)
        active = store.available_policy(conn, active_policy(policies, now))
        if active is None:
            return SettlementPolicies(None, {})
        pending_versions = {
            row[0]
            for row in conn.execute(
                "SELECT DISTINCT s.rule_version_id FROM product_reward_training_sources s WHERE s.child_id=? "
                "AND NOT EXISTS (SELECT 1 FROM product_reward_processed_training p "
                "WHERE p.child_id=s.child_id AND p.source_event_id=s.completion_event_id)",
                (child.child_id,),
            )
        }
        approved = {
            policy.version: policy
            for policy in policies
            if policy.training is not None
            and (policy is active or (policy.version in pending_versions and store.available_policy(conn, policy)))
        }
        return SettlementPolicies(active, approved)

    def read(
        self, session: ActiveSession, child: UUID, cursor: UUID | None, limit: int
    ) -> tuple[RewardView, str | None]:
        with store.transaction(self.access.settings) as conn:
            now = self.access.clock()
            scope = self.authority(conn, session, str(child), now)
            policies = self.settlement_policies(conn, scope.activity, now)
            return self.snapshot(conn, scope, policies, now, cursor, limit)

    def snapshot(
        self,
        conn: sqlite3.Connection,
        scope: ActivityAuthority,
        policies: SettlementPolicies,
        now: datetime,
        cursor: UUID | None,
        limit: int,
    ) -> tuple[RewardView, str | None]:
        policy = policies.active
        child = scope.activity.child_id
        current = store.totals(conn, child)
        entries, next_cursor = store.ledger(conn, child, cursor, limit)
        available = catalog(self.assets, policy, now)
        outfits = store.outfit(conn, child)
        owned = store.owned_items(conn, child)
        indexed = {item.item_id: item for item in available.items}
        entitlements = set(owned)
        has_unavailable = any(
            not slot_available(slot, indexed.get(identifier), entitlements, outfits.slots)
            for slot, identifier in outfits.slots.items()
        )
        badges = badge_views(conn, scope, policy, now)
        badges = tuple(
            badge if badge.asset_id in available.assets else badge.model_copy(update={"asset_id": None})
            for badge in badges
        )
        pending = bool(pending_training(conn, child, policies, now, 1)) or any(
            badge.unlocked_at is None
            and badge.conditions
            and all(
                condition.current is not None and condition.current >= condition.target
                for condition in badge.conditions
            )
            for badge in badges
        )
        today = now.astimezone(ZoneInfo(scope.activity.timezone)).date()
        completed = conn.execute(
            "SELECT COUNT(*) FROM product_training_completions WHERE child_id=? AND completed_on=?",
            (child, today.isoformat()),
        ).fetchone()[0]
        return RewardView(
            child_id=child,
            timezone=scope.activity.timezone,
            policy_status="available" if policy is not None else "unavailable",
            policy_version=policy.version if policy else None,
            balance=current.balance if policy and (policy.training or current.revision) else None,
            balance_revision=current.revision,
            ledger=entries,
            level=level_view(conn, child, policy, current),
            badges=badges,
            owned_item_ids=owned,
            items=available.items,
            outfit=outfits,
            companion_asset_id=available.companion_asset_id,
            has_unavailable_equipment=has_unavailable,
            settlement_pending=pending,
            training_completed_today=completed,
        ), next_cursor

    def training(self, session: ActiveSession, child: UUID, event: UUID) -> TrainingReward:
        with store.transaction(self.access.settings) as conn:
            now = self.access.clock()
            scope = self.authority(conn, session, str(child), now)
            policies = self.settlement_policies(conn, scope.activity, now)
            result = training_reward(conn, str(child), event, policies, now)
            if result is None:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "没有这次训练的完成事件")
            return result

    def settle(self, session: ActiveSession, child: UUID) -> tuple[RewardView, str | None]:
        with store.transaction(self.access.settings, write=True) as conn:
            now = self.access.clock()
            scope = self.authority(conn, session, str(child), now)
            policies = self.settlement_policies(conn, scope.activity, now)
            policy = policy_required(policies.active)
            store.open_account(conn, str(child), policy)
            settle_training(conn, str(child), policies, now)
            settle_badges(conn, scope, policy, now)
            return self.snapshot(conn, scope, policies, now, None, 20)

    def exchange(
        self, session: ActiveSession, child: UUID, body: ExchangeRequest, key: UUID, request_id: str
    ) -> ExchangeReceipt:
        with store.transaction(self.access.settings, write=True) as conn:
            now = self.access.clock()
            child_id = str(child)
            _, configured = self.context(conn, session, child_id, now)
            previous = store.replay(conn, session, child_id, "exchange", key, body, ExchangeReceipt)
            if previous is not None:
                return previous
            policy = policy_required(configured)
            if body.item_id in store.owned_items(conn, child_id):
                raise ProductError(409, "ITEM_ALREADY_OWNED", "已拥有这件装扮")
            offered = next((item for item in policy.items if item.item_id == body.item_id), None)
            if offered is None:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "这件装扮暂不可兑换")
            quote = quote_for(policy, offered, now)
            if quote is None or quote.version != body.price_version:
                raise price_changed()
            current = store.totals(conn, child_id)
            matched(body.expected_balance_revision, current.revision, "星星余额已经变化，请重新确认兑换")
            if current.balance < quote.stars:
                raise ProductError(409, "INSUFFICIENT_BALANCE", "星星还不够，可以使用已有的装扮")
            self.verify_art(policy, {policy.companion_asset_id, offered.asset_id})
            scope, approved = self.context(conn, session, child_id, self.access.clock())
            now = self.access.clock()
            if approved != policy or quote_for(policy, offered, now) != quote:
                raise price_changed()
            store.open_account(conn, child_id, policy)
            exchange_id = uuid4()
            posting = store.Posting(exchange_id, "exchange", -quote.stars)
            result = store.post(conn, child_id, policy, posting, current, now)
            conn.execute(
                "INSERT INTO product_reward_entitlements(child_id,item_id,exchange_id,acquired_at) VALUES (?,?,?,?)",
                (child_id, body.item_id, str(exchange_id), now.timestamp()),
            )
            receipt = ExchangeReceipt(
                exchange_id=exchange_id,
                balance=result.balance,
                balance_revision=result.revision,
                owned_item_id=body.item_id,
                item_price=quote.stars,
                price_version=quote.version,
            )
            store.remember(conn, session, child_id, "exchange", key, body, receipt)
            store.outbox(conn, child_id, exchange_id, "rewards.item_exchanged", 1, now, receipt)
            audit(
                conn,
                scope,
                request_id,
                str(exchange_id),
                "rewards.exchange",
                now,
                AuditDiff(
                    fields=("balance", "ownedItemIds"),
                    revision=result.revision,
                ),
            )
            return receipt

    def save_outfit(
        self, session: ActiveSession, child: UUID, body: OutfitUpdate, key: UUID | None, request_id: str
    ) -> Outfit:
        with store.transaction(self.access.settings, write=True) as conn:
            now = self.access.clock()
            child_id = str(child)
            scope, configured = self.context(conn, session, child_id, now)
            previous = store.replay(conn, session, child_id, "outfit", key, body, Outfit)
            if previous is not None:
                return previous
            policy = policy_required(configured)
            saved = store.outfit(conn, child_id)
            matched(body.expected_revision, saved.revision, "装扮已在另一处保存，请核对最新搭配")
            available = catalog(self.assets, policy, now)
            verify_outfit(body.slots, available.items, store.owned_items(conn, child_id))
            if body.slots:
                selected = set(body.slots.values())
                assets = {item.asset_id for item in available.items if item.item_id in selected}
                self.verify_art(policy, assets | {available.companion_asset_id})
            store.open_account(conn, child_id, policy)
            if body.slots != saved.slots:
                saved = Outfit(slots=body.slots, revision=saved.revision + 1)
                conn.execute(
                    "INSERT INTO product_reward_outfits (child_id,slots_json,revision) VALUES (?,?,?) "
                    "ON CONFLICT(child_id) DO UPDATE SET slots_json=excluded.slots_json,revision=excluded.revision",
                    (child_id, store.SLOTS.dump_json(saved.slots).decode(), saved.revision),
                )
                store.outbox(conn, child_id, child, "rewards.outfit_saved", saved.revision, now, saved)
                audit(
                    conn,
                    scope,
                    request_id,
                    child_id,
                    "rewards.outfit_save",
                    now,
                    AuditDiff(
                        fields=("slots",),
                        revision=saved.revision,
                    ),
                )
            store.remember(conn, session, child_id, "outfit", key, body, saved)
            return saved

    def celebrate(
        self, session: ActiveSession, child: UUID, celebration: UUID, key: UUID | None = None
    ) -> CelebrationReceipt:
        with store.transaction(self.access.settings, write=True) as conn:
            now = self.access.clock()
            child_id = str(child)
            _, configured = self.context(conn, session, child_id, now)
            policy = policy_required(configured)
            row = conn.execute(
                "SELECT kind,resource_id,rule_version_id FROM product_reward_celebrations "
                "WHERE child_id=? AND celebration_id=?",
                (child_id, str(celebration)),
            ).fetchone()
            if row is None or not visible_celebration(row, policy):
                raise ProductError(404, "RESOURCE_NOT_FOUND", "这项庆祝当前不可用")
            claim = CelebrationClaim(celebration_id=celebration, session_id=session.session_id)
            original = store.replay(conn, session, child_id, "celebration", key, claim, CelebrationReceipt)
            if original is not None:
                return original
            changed = conn.execute(
                "UPDATE product_reward_celebrations SET seen_at=? "
                "WHERE child_id=? AND celebration_id=? AND seen_at IS NULL",
                (now.timestamp(), child_id, str(celebration)),
            ).rowcount
            receipt = CelebrationReceipt(celebration_id=celebration, celebrate=changed == 1)
            store.remember(conn, session, child_id, "celebration", key, claim, receipt)
            return receipt

    def asset(self, session: ActiveSession, child: UUID, asset_id: str) -> tuple[bytes, MediaType]:
        with store.transaction(self.access.settings) as conn:
            _, policy = self.context(conn, session, str(child), self.access.clock())
            asset = next((asset for asset in policy.assets if asset.asset_id == asset_id), None) if policy else None
            result = read_asset(self.assets, asset) if asset is not None else None
            if result is None:
                raise ProductError(404, "RESOURCE_NOT_FOUND", "伙伴素材暂不可用")
            return result

    def verify_art(self, policy: RewardPolicy, identifiers: set[str | None]) -> None:
        if None in identifiers or any(
            read_asset(self.assets, asset) is None for asset in policy.assets if asset.asset_id in identifiers
        ):
            raise ProductError(409, "OUTFIT_ASSET_UNAVAILABLE", "伙伴或装扮素材暂不可用")


def visible_celebration(row: sqlite3.Row, policy: RewardPolicy) -> bool:
    if row["kind"] == "level":
        return row["rule_version_id"] == policy.version and any(
            str(level.level) == row["resource_id"] for level in policy.levels
        )
    return any(
        badge.badge_id == row["resource_id"] and badge.rule_version_id == row["rule_version_id"]
        for badge in policy.badges
    )
