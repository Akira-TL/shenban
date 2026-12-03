from datetime import datetime
from pathlib import Path
from typing import Annotated, Self
from uuid import UUID

from pydantic import Field, StrictInt, model_validator

from shenban.product.errors import ProductError
from shenban.product.ops_datasets.policy import environment_path
from shenban.product.ops_training.models import Commit, Family, Parameters, TrainingProfile
from shenban.product.report_authority.models import ApprovalModel, Reference, Validity
from shenban.product.report_authority.policy import load_approval_document


class ApprovedRecipe(ApprovalModel):
    model_family: Family
    recipe_ref: Reference
    code_commits: Annotated[tuple[Commit, ...], Field(min_length=1, max_length=100)]
    max_epochs: Annotated[StrictInt, Field(ge=1)]
    max_batch_size: Annotated[StrictInt, Field(ge=1)]
    max_learning_rate: Annotated[float, Field(gt=0, allow_inf_nan=False)]

    def allows(self, commit: str, parameters: Parameters) -> bool:
        return (
            commit in self.code_commits
            and parameters.epochs <= self.max_epochs
            and parameters.batch_size <= self.max_batch_size
            and parameters.learning_rate <= self.max_learning_rate
        )

    def public(self) -> TrainingProfile:
        return TrainingProfile(
            model_family=self.model_family,
            code_commits=self.code_commits,
            max_epochs=self.max_epochs,
            max_batch_size=self.max_batch_size,
            max_learning_rate=self.max_learning_rate,
        )


class ApprovedTraining(Validity):
    project_id: Reference
    org_id: Reference
    approval_ref: Reference
    recipes: Annotated[tuple[ApprovedRecipe, ...], Field(min_length=1, max_length=4)]

    @model_validator(mode="after")
    def unique_families(self) -> Self:
        if len({item.model_family for item in self.recipes}) != len(self.recipes):
            raise ValueError("每个模型家族只允许一个当前训练配置")
        return self


class TrainingPolicies(ApprovalModel):
    policies: tuple[ApprovedTraining, ...]


class TrainingPolicy:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or environment_path("SHENBAN_OPS_TRAINING_POLICIES_PATH")

    def lookup(self, project: UUID, org: UUID, now: datetime) -> ApprovedTraining | None:
        if self.path is None:
            return None
        try:
            materials = load_approval_document(self.path, TrainingPolicies)
        except (OSError, ValueError):
            return None
        matches = tuple(
            policy
            for policy in materials.policies
            if policy.project_id == project and policy.org_id == org and policy.valid_at(now)
        )
        return matches[0] if len(matches) == 1 else None

    def recipe(
        self,
        project: UUID,
        org: UUID,
        family: Family,
        commit: str,
        params: Parameters,
        now: datetime,
    ) -> tuple[ApprovedTraining, ApprovedRecipe]:
        policy = self.lookup(project, org, now)
        if policy is None:
            raise ProductError(503, "TRAINING_POLICY_UNAVAILABLE", "训练配置尚未通过项目审批", retryable=True)
        recipe = next((item for item in policy.recipes if item.model_family == family), None)
        if recipe is None or not recipe.allows(commit, params):
            raise ProductError(422, "TRAINING_POLICY_DENIED", "模型家族、代码版本或参数超出该项目获准的范围")
        return policy, recipe
