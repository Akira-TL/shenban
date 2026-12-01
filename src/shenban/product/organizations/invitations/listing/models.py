import unicodedata
from typing import Annotated

from pydantic import Field, field_validator

from shenban.product.errors import ApiModel
from shenban.product.organizations.invitations.models import InvitationStatus
from shenban.product.organizations.members.models import MemberRole


class InvitationFilters(ApiModel):
    q: Annotated[str, Field(max_length=100)] = ""
    role: MemberRole | None = None
    status: InvitationStatus | None = None

    @field_validator("q")
    @classmethod
    def normalized_query(cls, value: str) -> str:
        return unicodedata.normalize("NFC", value.strip())
