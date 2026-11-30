from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import AwareDatetime

from shenban.product.errors import ApiModel

type DataOrigin = Literal["real", "synthetic"]


class AvatarView(ApiModel):
    asset_id: str
    width: int
    height: int
    byte_size: int
    mime_type: Literal["image/webp"] = "image/webp"
    expires_at: AwareDatetime | None
    data_origin: DataOrigin


class AvatarRecord(ApiModel):
    asset_id: str
    owner_id: str
    scope_child_id: str | None
    onboarding_consent_id: str | None
    committed_child_id: str | None
    width: int
    height: int
    byte_size: int
    mime_type: Literal["image/webp"]
    created_at: AwareDatetime
    expires_at: AwareDatetime
    data_origin: DataOrigin

    def view(self) -> AvatarView:
        return AvatarView(
            asset_id=self.asset_id,
            width=self.width,
            height=self.height,
            byte_size=self.byte_size,
            mime_type=self.mime_type,
            expires_at=None if self.committed_child_id is not None else self.expires_at,
            data_origin=self.data_origin,
        )


class PreparedAvatar(ApiModel):
    consent_id: str
    reserved_child_id: str
    actor_id: str
    profile_digest: str
    verification_ref: str
    policy_version: str
    policy_digest: str
    data_origin: DataOrigin
    expires_at: AwareDatetime
    child_id: str | None


class ChildAuthority(ApiModel):
    child_id: str
    avatar_asset_id: str | None
    data_origin: DataOrigin


@dataclass(frozen=True)
class UploadTarget:
    scope_child_id: str | None
    onboarding_consent_id: str | None
    data_origin: DataOrigin
    expires_at: datetime
    preparation: PreparedAvatar | None = None


class UploadReceipt(ApiModel):
    owner_id: str
    key_digest: str
    request_digest: str
    asset_id: str
