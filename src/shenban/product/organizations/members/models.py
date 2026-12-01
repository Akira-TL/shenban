import unicodedata
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, field_validator

from shenban.product.errors import ApiModel
from shenban.product.identity.models import MembershipView

MemberRole = Literal[
    "therapist", "collaborator", "teacher", "algorithm", "annotator", "support", "reviewer", "release_executor", "admin"
]
MemberStatus = Literal["invited", "active", "suspended", "expired"]


class MemberFilters(ApiModel):
    q: Annotated[str, Field(max_length=100)] = ""
    role: MemberRole | None = None
    status: MemberStatus | None = None

    @field_validator("q")
    @classmethod
    def normalized_query(cls, value: str) -> str:
        return unicodedata.normalize("NFC", value.strip())


class MemberView(MembershipView):
    display_name: Annotated[str, Field(min_length=1, max_length=30)]
    created_at: AwareDatetime
    updated_at: AwareDatetime
    created_by: str


class OrganizationChoice(ApiModel):
    org_id: str
    name: str
    data_origin: Literal["synthetic", "real"]
    membership_id: str
    membership_revision: int = Field(ge=1)
    expires_at: AwareDatetime


class RoleCount(ApiModel):
    role: MemberRole
    count: int = Field(ge=0)


class MemberSummary(ApiModel):
    org_id: str
    total_member_count: int = Field(ge=0)
    effective_member_count: int = Field(ge=0)
    pending_invitation_count: int = Field(ge=0)
    role_counts: tuple[RoleCount, ...]
