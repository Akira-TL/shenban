from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import ConfigDict, Field, model_validator

from shenban.product.contents.models import AgeRange, Instant, Label, Locale, Positive, Reason, Text
from shenban.product.errors import ApiModel
from shenban.product.grants.models import DataOrigin

PlanKind = Literal["recognition", "voice"]
ItemCategory = Literal["syllable", "word", "sentence"]


class FrozenPlanModel(ApiModel):
    model_config = ConfigDict(frozen=True)


class EstimatedMinutes(FrozenPlanModel):
    min: Positive
    max: Positive

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.max < self.min:
            raise ValueError("预估分钟数的上限早于下限")
        return self


class CollectionPlanItem(FrozenPlanModel):
    item_id: UUID
    category: ItemCategory
    content_version_id: UUID


class PublishedPlanItem(CollectionPlanItem):
    text: Text
    audio_asset_id: UUID


class CollectionPlanManifest(FrozenPlanModel):
    collection_plan_id: UUID
    collection_plan_version_id: UUID
    version: Positive
    data_origin: DataOrigin
    kind: PlanKind
    locale: Locale
    age_range: AgeRange
    title: Label
    estimated_minutes: EstimatedMinutes
    items: Annotated[tuple[CollectionPlanItem, ...], Field(min_length=1)]
    quality_policy_ref: UUID
    quality_policy_version: Label
    device_notes: Text
    created_by: UUID

    @model_validator(mode="after")
    def unique_items(self) -> Self:
        if len({item.item_id for item in self.items}) != len(self.items):
            raise ValueError("同一采集计划内的题目标识必须唯一")
        return self


class CollectionPlanVersion(CollectionPlanManifest):
    items: Annotated[tuple[PublishedPlanItem, ...], Field(min_length=1)]
    review_ref: UUID
    review_version: Label
    reviewed_at: Instant
    expires_at: Instant | None
    published_at: Instant


class CollectionPlanApproval(FrozenPlanModel):
    plan: CollectionPlanManifest
    review_ref: UUID
    review_version: Label
    reviewed_by: UUID
    reviewed_at: Instant
    review_status: Literal["approved"]
    expires_at: Instant | None

    @model_validator(mode="after")
    def independent_and_ordered(self) -> Self:
        if self.reviewed_by == self.plan.created_by:
            raise ValueError("采集计划需由作者以外的人员独立审核")
        if self.expires_at is not None and self.expires_at <= self.reviewed_at:
            raise ValueError("审核截止时间须晚于审核时间")
        return self

    def published_version(self, items: tuple[PublishedPlanItem, ...], published_at: datetime) -> CollectionPlanVersion:
        return CollectionPlanVersion(
            **self.plan.model_dump(exclude={"items"}),
            items=items,
            review_ref=self.review_ref,
            review_version=self.review_version,
            reviewed_at=self.reviewed_at,
            expires_at=self.expires_at,
            published_at=published_at,
        )


class PlanWithdrawal(FrozenPlanModel):
    collection_plan_version_id: UUID
    withdrawn_by: UUID
    reason: Reason


class PlanWithdrawalReceipt(PlanWithdrawal):
    withdrawn_at: Instant
