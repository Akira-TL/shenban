from pathlib import Path
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, ValidationError, model_validator

from shenban.product.errors import ApiModel, ProductError

CATALOG_PATH = Path(__file__).resolve().parents[4] / "frontend/public/assets/avatars/v1/catalog.json"


class CatalogAvatar(ApiModel):
    asset_id: UUID
    slug: Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,63}$")]
    name: Annotated[str, Field(min_length=1, max_length=24)]
    src: str

    @model_validator(mode="after")
    def valid_source(self) -> Self:
        prefix = f"/assets/avatars/v1/{self.slug}."
        if self.src not in (f"{prefix}png", f"{prefix}webp"):
            raise ValueError("头像地址必须引用本版本的独立资源")
        return self


class CatalogGroup(ApiModel):
    group_id: Literal["explorers", "animals", "fantasy"]
    title: Annotated[str, Field(min_length=1, max_length=40)]
    avatars: Annotated[tuple[CatalogAvatar, ...], Field(min_length=3, max_length=3)]


class AvatarCatalog(ApiModel):
    schema_version: Literal[1]
    version: Literal["avatars-v1"]
    groups: Annotated[tuple[CatalogGroup, ...], Field(min_length=3, max_length=3)]

    @model_validator(mode="after")
    def unique_assets(self) -> Self:
        avatars = tuple(avatar for group in self.groups for avatar in group.avatars)
        if (
            len({group.group_id for group in self.groups}) != 3
            or len({avatar.asset_id for avatar in avatars}) != 9
            or len({avatar.slug for avatar in avatars}) != 9
        ):
            raise ValueError("头像目录必须包含三组九款不同资源")
        return self


def catalog() -> AvatarCatalog:
    try:
        with CATALOG_PATH.open("rb") as source:
            payload = source.read(65537)
        if len(payload) > 65536:
            raise ValueError("头像目录超过读取上限")
        return AvatarCatalog.model_validate_json(payload)
    except (OSError, ValueError, ValidationError) as error:
        raise ProductError(503, "SERVICE_UNAVAILABLE", "头像目录暂时不可用，请稍后重试") from error


def builtin(asset_id: str) -> CatalogAvatar | None:
    try:
        value = UUID(asset_id)
    except ValueError:
        return None
    return next((avatar for group in catalog().groups for avatar in group.avatars if avatar.asset_id == value), None)


def is_builtin(asset_id: str) -> bool:
    return builtin(asset_id) is not None
