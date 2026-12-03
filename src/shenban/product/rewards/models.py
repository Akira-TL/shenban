from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StrictInt, StringConstraints

from shenban.product.contents.models import Instant
from shenban.product.errors import ApiModel

Code = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]*$")]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Quantity = Annotated[StrictInt, Field(ge=0, le=2**53 - 1)]
BadgeCategory = Literal["expression", "persistence", "progress", "special"]
ShopGroup = Literal["recommended", "popular", "limited"]
TrainingRewardStatus = Literal["credited", "pending", "ineligible", "daily_limit", "unavailable"]
OutfitCategory = Literal["clothing", "accessory", "effect", "scene"]
BadgeMetric = Literal[
    "training_completions",
    "training_streak_days",
    "distinct_training_contents",
    "confirmed_expressions",
    "expression_streak_days",
    "distinct_expression_scenes",
]


class OutfitUpdate(ApiModel):
    slots: Annotated[dict[Code, Code], Field(max_length=24)]
    expected_revision: Quantity


class ExchangeRequest(ApiModel):
    item_id: Code
    price_version: Annotated[str, Field(min_length=1, max_length=160)]
    expected_balance_revision: Quantity


class ExchangeReceipt(ApiModel):
    exchange_id: UUID
    balance: Quantity
    balance_revision: Quantity
    owned_item_id: Code
    item_price: Quantity
    price_version: str


class Outfit(ApiModel):
    slots: dict[Code, Code]
    revision: Quantity


class LedgerEntry(ApiModel):
    entry_id: UUID
    source_event_id: UUID
    rule_version_id: Code
    kind: Literal["training", "exchange"]
    delta: int
    balance_after: Quantity
    growth_delta: Quantity
    created_at: Instant


class Level(ApiModel):
    level: Quantity
    name: Label
    growth: Quantity
    minimum_growth: Quantity
    next_growth: Quantity | None
    celebration_id: UUID | None = None
    unlocked_item_ids: tuple[Code, ...] = ()


class PriceQuote(ApiModel):
    stars: Quantity
    version: str
    expires_at: Instant


class OutfitItem(ApiModel):
    item_id: Code
    name: Label
    category: OutfitCategory
    slot: Code
    slot_name: Label
    layer: int
    conflicts_with: tuple[Code, ...]
    asset_id: Code | None
    shop_groups: tuple[ShopGroup, ...]
    price: PriceQuote | None


class BadgeProgress(ApiModel):
    condition_id: Code
    label: Label
    metric: BadgeMetric
    current: Quantity | None
    target: Quantity


class Badge(ApiModel):
    badge_id: Code
    rule_version_id: Code
    name: Label
    description: str
    category: BadgeCategory
    asset_id: Code | None
    conditions: tuple[BadgeProgress, ...]
    unlocked_at: Instant | None
    celebration_id: UUID | None
    retired: bool = False


class Rewards(ApiModel):
    child_id: UUID
    timezone: str
    policy_status: Literal["available", "unavailable"]
    policy_version: Code | None
    balance: Quantity | None
    balance_revision: Quantity
    ledger: tuple[LedgerEntry, ...]
    level: Level | None
    badges: tuple[Badge, ...]
    owned_item_ids: tuple[Code, ...]
    items: tuple[OutfitItem, ...]
    outfit: Outfit
    companion_asset_id: Code | None
    has_unavailable_equipment: bool
    settlement_pending: bool
    training_completed_today: Quantity


class TrainingReward(ApiModel):
    completion_event_id: UUID
    status: TrainingRewardStatus
    ledger_entry_id: UUID | None = None
    stars: Quantity | None = None
    growth: Quantity | None = None


class CelebrationClaim(ApiModel):
    celebration_id: UUID
    session_id: str


class CelebrationReceipt(ApiModel):
    celebration_id: UUID
    celebrate: bool


class EntryEvent(ApiModel):
    entry_id: UUID
    balance_revision: Quantity


class CelebrationEvent(ApiModel):
    policy_version: Code
    celebration_id: UUID
