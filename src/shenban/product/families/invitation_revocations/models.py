import unicodedata
from dataclasses import dataclass, field
from typing import Annotated, Literal

from pydantic import Field, field_validator

from shenban.product.families.invitations.models import FamilyBoundaryModel, Revision
from shenban.product.families.invitations.resources import FamilyInvitationView


class RevokeFamilyInvitation(FamilyBoundaryModel):
    reason: Annotated[str, Field(strict=True, min_length=1, max_length=2000, repr=False)]
    expected_revision: Revision

    @field_validator("reason", mode="before")
    @classmethod
    def normalized_reason(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("请填写撤回原因")
        return unicodedata.normalize("NFC", value.strip())


class FamilyInvitationRevocationOperation(FamilyBoundaryModel):
    operation_id: str
    child_id: str
    status: Literal["completed"] = "completed"
    result: FamilyInvitationView


@dataclass(frozen=True)
class StoredRevocation:
    operation: FamilyInvitationRevocationOperation
    before: FamilyInvitationView
    request: RevokeFamilyInvitation = field(repr=False)
