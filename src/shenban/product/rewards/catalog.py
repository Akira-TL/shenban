from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from shenban.product.errors import ProductError
from shenban.product.rewards.assets import asset_available
from shenban.product.rewards.models import OutfitItem, PriceQuote
from shenban.product.rewards.policy import RewardPolicy


@dataclass(frozen=True)
class Catalog:
    companion_asset_id: str | None
    items: tuple[OutfitItem, ...]
    assets: frozenset[str]


def catalog(root: Path | None, policy: RewardPolicy | None, now: datetime) -> Catalog:
    if policy is None:
        return Catalog(None, (), frozenset())
    assets = frozenset(asset.asset_id for asset in policy.assets if asset_available(root, asset))
    companion = policy.companion_asset_id if policy.companion_asset_id in assets else None
    items: list[OutfitItem] = []
    for item in policy.items:
        available = item.asset_id if companion and item.asset_id in assets else None
        price = item.price
        quote = None
        if available and price is not None and price.valid_at(now):
            quote = PriceQuote(
                stars=price.stars,
                version=f"{policy.version}:{price.version}:{price.stars}",
                expires_at=min(price.expires_at, policy.expires_at),
            )
        items.append(
            OutfitItem(
                item_id=item.item_id,
                name=item.name,
                category=item.category,
                slot=item.slot,
                slot_name=item.slot_name,
                layer=item.layer,
                conflicts_with=item.conflicts_with,
                asset_id=available,
                shop_groups=item.shop_groups,
                price=quote,
            )
        )
    return Catalog(companion, tuple(items), assets)


def slot_available(slot: str, item: OutfitItem | None, owned: set[str], slots: dict[str, str]) -> bool:
    return (
        item is not None
        and item.asset_id is not None
        and slot == item.slot
        and item.item_id in owned
        and not any(other in slots for other in item.conflicts_with)
    )


def verify_outfit(slots: dict[str, str], items: tuple[OutfitItem, ...], owned: tuple[str, ...]) -> None:
    indexed, entitlements = {item.item_id: item for item in items}, set(owned)
    for slot, identifier in slots.items():
        if identifier not in entitlements:
            raise ProductError(409, "ITEM_NOT_OWNED", "请先选择已经拥有的装扮")
        if not slot_available(slot, indexed.get(identifier), entitlements, slots):
            raise ProductError(409, "OUTFIT_INCOMPATIBLE", "这件装扮暂不可用，或与当前部位搭配不合适")
