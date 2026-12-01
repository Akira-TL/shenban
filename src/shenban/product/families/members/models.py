from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, StrictInt

from shenban.product.errors import ApiModel


class FamilyMember(ApiModel):
    relationship_id: str
    child_id: str
    guardian_id: str
    display_name: Annotated[str, Field(min_length=1, max_length=30)]
    account_status: Literal["active", "suspended"]
    role: Literal["primary", "co_guardian"]
    relationship_status: Literal["pending", "verified", "revoked"]
    verified_at: AwareDatetime | None
    archived_at: AwareDatetime | None
    revision: Annotated[StrictInt, Field(ge=1)]
    created_at: AwareDatetime
    updated_at: AwareDatetime
    created_by: str
    data_origin: Literal["synthetic", "real"]


@dataclass(frozen=True)
class FamilyMemberPage:
    members: tuple[FamilyMember, ...]
    next_cursor: str | None
