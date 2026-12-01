import base64
import binascii
from dataclasses import dataclass
from uuid import UUID

from pydantic import AwareDatetime, ValidationError

from shenban.product.errors import ApiModel, FieldError, ProductError
from shenban.product.organizations.invitations.listing.models import InvitationFilters
from shenban.product.organizations.invitations.models import MemberInvitation


class InvitationCursor(ApiModel):
    actor_id: UUID
    org_id: UUID
    filters: InvitationFilters
    created_at: AwareDatetime
    invitation_id: UUID

    def encode(self) -> str:
        return base64.urlsafe_b64encode(self.model_dump_json(by_alias=True).encode()).decode().rstrip("=")


def decode_cursor(value: str | None, actor_id: str, org_id: str, filters: InvitationFilters) -> InvitationCursor | None:
    if value is None:
        return None
    try:
        if not value or len(value) > 2048:
            raise ValueError
        decoded = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
        cursor = InvitationCursor.model_validate_json(decoded)
        if str(cursor.actor_id) != actor_id or str(cursor.org_id) != org_id or cursor.filters != filters:
            raise ValueError
        return cursor
    except (ValueError, ValidationError, binascii.Error):
        raise ProductError(
            422,
            "VALIDATION_FAILED",
            "邀请列表位置无效，请重新加载",
            (FieldError(field="cursor", code="INVALID_FIELD", message="位置与账号、机构或筛选方式不一致"),),
        ) from None


@dataclass(frozen=True)
class InvitationPage:
    invitations: tuple[MemberInvitation, ...]
    next_cursor: str | None
