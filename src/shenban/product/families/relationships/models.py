import unicodedata
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, StrictInt, field_validator, model_validator

from shenban.product.errors import ApiModel
from shenban.product.families.members.models import FamilyMember


class RevokeFamilyRelationship(ApiModel):
    reason: Annotated[str, Field(min_length=1, max_length=2000)]
    expected_revision: Annotated[StrictInt, Field(gt=0)]

    @field_validator("reason")
    @classmethod
    def normalized_reason(cls, value: str) -> str:
        result = unicodedata.normalize("NFC", value.strip())
        if not result or len(result) > 2000 or "\x00" in result:
            raise ValueError("请填写1至2000字的撤销原因")
        return result


class FamilyRelationshipOperation(ApiModel):
    operation_id: str
    child_id: str
    status: Literal["completed"] = "completed"
    result: FamilyMember

    @model_validator(mode="after")
    def bound_result(self) -> Self:
        UUID(self.operation_id)
        UUID(self.child_id)
        if (
            self.result.child_id != self.child_id
            or self.result.role != "co_guardian"
            or self.result.relationship_status != "revoked"
        ):
            raise ValueError("关系原操作与撤销事实不一致")
        return self


class FamilyRelationshipRevokedEvent(ApiModel):
    relationship_id: str
    child_id: str
    guardian_id: str
    status: Literal["revoked"] = "revoked"
    revision: Annotated[StrictInt, Field(gt=0)]
