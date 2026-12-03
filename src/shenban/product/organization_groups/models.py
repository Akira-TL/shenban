from datetime import date
from typing import Annotated
from uuid import UUID

from pydantic import ConfigDict, Field, StrictInt, field_validator

from shenban.product.errors import ApiModel
from shenban.product.organizations.invitations.models import clean_text


class SaveGroup(ApiModel):
    model_config = ConfigDict(populate_by_name=False, validate_by_name=False)

    name: Annotated[str, Field(min_length=1, max_length=80)]
    child_ids: tuple[UUID, ...]
    expected_revision: Annotated[StrictInt, Field(ge=0)]

    @field_validator("name", mode="before")
    @classmethod
    def normalize_name(cls, value: object) -> str:
        return clean_text(value)

    @field_validator("child_ids")
    @classmethod
    def normalize_child_ids(cls, value: tuple[UUID, ...]) -> tuple[UUID, ...]:
        return tuple(sorted(set(value)))


class GroupView(ApiModel):
    group_id: UUID
    name: str
    revision: int


class OrganizationGroupList(ApiModel):
    org_id: str
    name: str
    timezone: str
    today: date
    groups: tuple[GroupView, ...]
