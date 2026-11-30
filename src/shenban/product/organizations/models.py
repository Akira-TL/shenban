import unicodedata
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, field_validator

from shenban.product.errors import ApiModel
from shenban.product.identity.models import MembershipView


class OrganizationView(ApiModel):
    org_id: str
    name: str
    status: Literal["active", "suspended"]
    data_origin: Literal["synthetic", "real"]
    revision: int = Field(ge=1)
    created_at: datetime
    updated_at: datetime
    created_by: str


class BootstrapRequest(ApiModel):
    name: Annotated[str, Field(min_length=1, max_length=80)]
    administrator_id: UUID
    expires_at: AwareDatetime
    operation_id: UUID

    @field_validator("name", mode="before")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        value = unicodedata.normalize("NFC", value.strip())
        if any(unicodedata.category(char).startswith("C") for char in value):
            raise ValueError("机构名称不能含控制字符")
        return value

    @field_validator("expires_at")
    @classmethod
    def utc_expiry(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)


class BootstrapResult(ApiModel):
    operation_id: UUID
    organization: OrganizationView
    membership: MembershipView
