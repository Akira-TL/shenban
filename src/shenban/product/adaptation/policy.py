import os
from datetime import datetime
from importlib.util import find_spec
from pathlib import Path
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, ValidationError, model_validator

from shenban.asr.config import ModelConfig
from shenban.product.collections.plans.models import CollectionPlanVersion
from shenban.product.contents.models import Instant, Label, Positive
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.grants.models import DataOrigin

REPOSITORY = Path(__file__).resolve().parents[4]
PERSONAL_RUNNER = REPOSITORY / "scripts/asr/personal-adaptation.sh"
POLICY_ENV = "SHENBAN_PERSONAL_ADAPTATION_POLICIES"


class AdaptationPolicy(FrozenModel):
    policy_ref: UUID
    plan_version_id: UUID
    kind: Literal["recognition_adaptation"]
    data_origin: DataOrigin
    locale: Label
    quality_policy_ref: UUID
    quality_policy_version: Label
    created_by: UUID
    reviewed_by: UUID
    review_ref: UUID
    review_status: Literal["approved"]
    source_ref: Label
    reviewed_at: Instant
    expires_at: Instant
    model: ModelConfig
    device: Literal["cpu", "cuda"]
    steps: Positive
    rank: Positive
    learning_rate: Annotated[float, Field(gt=0, allow_inf_nan=False)]
    seed: Annotated[int, Field(ge=0, lt=2**63, strict=True)]
    thread_count: Positive
    minimum_training_samples: Positive
    validation_item_ids: Annotated[tuple[UUID, ...], Field(min_length=1)]
    test_item_ids: Annotated[tuple[UUID, ...], Field(min_length=1)]
    max_validation_cer_delta: Annotated[float, Field(allow_inf_nan=False)]
    max_test_cer_delta: Annotated[float, Field(allow_inf_nan=False)]
    maximum_runtime_seconds: Positive

    @model_validator(mode="after")
    def validity(self) -> Self:
        held_out = self.validation_item_ids + self.test_item_ids
        if len(held_out) != len(set(held_out)):
            raise ValueError("验证与独立复测题目必须分开")
        if self.reviewed_by == self.created_by or self.reviewed_at >= self.expires_at:
            raise ValueError("适配条件须有有效的独立审核")
        return self


class PolicyFile(FrozenModel):
    policies: tuple[AdaptationPolicy, ...]


def unavailable(message: str) -> ProductError:
    return ProductError(503, "ADAPTATION_POLICY_UNAVAILABLE", message)


def approved_policy(plan: CollectionPlanVersion, now: datetime) -> AdaptationPolicy:
    filename = os.environ.get(POLICY_ENV)
    if not filename:
        raise unavailable("还没有为这个采集计划批准个人识别适配条件。")
    try:
        with Path(filename).open("rb") as file:
            supplied = file.read(1024 * 1024 + 1)
        if len(supplied) > 1024 * 1024:
            raise ValueError
        policies = PolicyFile.model_validate_json(supplied).policies
    except (OSError, ValidationError, ValueError):
        raise unavailable("适配条件配置暂时无法核对。") from None
    matched = tuple(policy for policy in policies if policy.plan_version_id == plan.collection_plan_version_id)
    if len(matched) != 1:
        raise unavailable("当前计划没有唯一获准的适配条件。")
    policy = matched[0]
    if (
        not policy.reviewed_at <= now < policy.expires_at
        or policy.data_origin != plan.data_origin
        or policy.locale.casefold() != plan.locale.casefold()
        or policy.quality_policy_ref != plan.quality_policy_ref
        or policy.quality_policy_version != plan.quality_policy_version
        or plan.kind != "recognition"
    ):
        raise unavailable("适配条件和当前采集计划、用途或有效期不一致。")
    required = set(policy.validation_item_ids + policy.test_item_ids)
    plan_items = {item.item_id for item in plan.items}
    if not required <= plan_items or len(plan_items - required) < policy.minimum_training_samples:
        raise unavailable("获准配置的训练、验证和复测题目与采集计划不一致。")
    return policy


def require_runtime(policy: AdaptationPolicy) -> None:
    model = REPOSITORY / policy.model.local_directory
    if (
        not PERSONAL_RUNNER.is_file()
        or not model.is_dir()
        or not (model / "config.json").is_file()
        or not (model / "model.safetensors").is_file()
        or any(find_spec(module) is None for module in ("torch", "transformers", "peft", "accelerate"))
    ):
        raise ProductError(503, "ADAPTATION_RUNTIME_UNAVAILABLE", "当前运行环境没有可用的本地识别适配程序和基座。")
