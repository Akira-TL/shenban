from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, StrictInt, model_validator

from shenban.product.contents.models import Instant
from shenban.product.report_authority.models import ApprovalModel, Reference, Validity
from shenban.product.report_authority.policy import load_approval_document
from shenban.product.rewards.models import BadgeCategory, BadgeMetric, Code, Label, OutfitCategory, ShopGroup

PositiveAmount = Annotated[StrictInt, Field(gt=0, le=1_000_000)]
Amount = Annotated[StrictInt, Field(ge=0, le=1_000_000)]


class Asset(ApprovalModel):
    asset_id: Code
    filename: Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]*\.(webp|png)$", max_length=128)]
    license_ref: Reference


class TrainingRule(ApprovalModel):
    stars: Amount
    growth: Amount
    max_awards_per_day: PositiveAmount
    content_version_ids: Annotated[tuple[UUID, ...], Field(min_length=1, max_length=500)]
    scheduled_only: bool

    @model_validator(mode="after")
    def grants_value(self) -> Self:
        if not (self.stars or self.growth):
            raise ValueError("训练奖励至少包含星星或成长值")
        return self


class LevelRule(ApprovalModel):
    level: PositiveAmount
    name: Label
    minimum_growth: Amount
    unlock_item_ids: Annotated[tuple[Code, ...], Field(max_length=300)] = ()


class Price(Validity):
    version: Code
    stars: PositiveAmount


class ItemRule(ApprovalModel):
    item_id: Code
    name: Label
    category: OutfitCategory
    slot: Code
    slot_name: Label
    layer: Annotated[StrictInt, Field(ge=0, le=100)]
    conflicts_with: Annotated[tuple[Code, ...], Field(max_length=24)] = ()
    asset_id: Code
    shop_groups: Annotated[tuple[ShopGroup, ...], Field(max_length=3)] = ()
    price: Price | None = None


class BadgeCondition(ApprovalModel):
    condition_id: Code
    label: Label
    metric: BadgeMetric
    target: PositiveAmount


class BadgeRule(ApprovalModel):
    badge_id: Code
    rule_version_id: Code
    name: Label
    description: Annotated[str, Field(min_length=1, max_length=600)]
    category: BadgeCategory
    asset_id: Code | None = None
    conditions: Annotated[tuple[BadgeCondition, ...], Field(min_length=1, max_length=10)]

    @model_validator(mode="after")
    def unique_conditions(self) -> Self:
        if len({condition.condition_id for condition in self.conditions}) != len(self.conditions):
            raise ValueError("同一勋章内条件编号须唯一")
        return self


class RewardPolicy(Validity):
    version: Code
    approval_ref: Reference
    data_origin: Literal["real", "synthetic"]
    badge_evidence_from: Instant | None = None
    training: TrainingRule | None = None
    levels: Annotated[tuple[LevelRule, ...], Field(max_length=100)] = ()
    assets: Annotated[tuple[Asset, ...], Field(max_length=500)] = ()
    companion_asset_id: Code | None = None
    items: Annotated[tuple[ItemRule, ...], Field(max_length=300)] = ()
    badges: Annotated[tuple[BadgeRule, ...], Field(max_length=100)] = ()

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.badges and self.badge_evidence_from is None:
            raise ValueError("提供勋章规则时须明确可使用的证据起始时间")
        asset_ids = {asset.asset_id for asset in self.assets}
        item_ids = {item.item_id for item in self.items}
        badge_ids = {badge.badge_id for badge in self.badges}
        if (len(asset_ids), len(item_ids), len(badge_ids)) != (len(self.assets), len(self.items), len(self.badges)):
            raise ValueError("素材、装扮及勋章在对应目录内须使用唯一编号")
        if self.companion_asset_id is not None and self.companion_asset_id not in asset_ids:
            raise ValueError("伙伴素材须引用已批准的资产")
        if any(item.asset_id not in asset_ids or item.slot in item.conflicts_with for item in self.items):
            raise ValueError("装扮须引用已批准的素材和有效部位")
        if any(badge.asset_id not in asset_ids for badge in self.badges if badge.asset_id is not None):
            raise ValueError("勋章须引用已批准的图标")
        if self.levels and self.levels[0].minimum_growth != 0:
            raise ValueError("最低等级的成长起点必须为零")
        unlocks = [item_id for level in self.levels for item_id in level.unlock_item_ids]
        if len(set(unlocks)) != len(unlocks) or not set(unlocks).issubset(item_ids):
            raise ValueError("同一策略的升级装扮须明确归属一个等级并引用已批准的物品")
        if self.levels and self.levels[0].unlock_item_ids:
            raise ValueError("升级装扮须从有实际成长门槛的等级开始配置")
        for previous, current in zip(self.levels, self.levels[1:]):
            if previous.level >= current.level or previous.minimum_growth >= current.minimum_growth:
                raise ValueError("等级及成长门槛必须递增")
        return self


class RewardApprovals(ApprovalModel):
    policies: Annotated[tuple[RewardPolicy, ...], Field(max_length=20)]

    @model_validator(mode="after")
    def unambiguous(self) -> Self:
        if len({policy.version for policy in self.policies}) != len(self.policies):
            raise ValueError("激励规则版本须唯一")
        for origin in ("real", "synthetic"):
            policies = sorted(
                (policy for policy in self.policies if policy.data_origin == origin),
                key=lambda policy: policy.valid_from,
            )
            if any(a.expires_at > b.valid_from for a, b in zip(policies, policies[1:])):
                raise ValueError("同来源的激励规则有效期不能重叠")
        return self


def configured_policies(path: Path | None, origin: str) -> tuple[RewardPolicy, ...]:
    if path is None:
        return ()
    try:
        document = load_approval_document(path, RewardApprovals)
    except (OSError, ValueError):
        return ()
    return tuple(policy for policy in document.policies if policy.data_origin == origin)


def active_policy(policies: tuple[RewardPolicy, ...], now: datetime) -> RewardPolicy | None:
    return next((policy for policy in policies if policy.valid_at(now)), None)
