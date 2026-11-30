from pathlib import Path
from shutil import copy2

from shenban.product.avatars.catalog import AvatarCatalog, CatalogAvatar, CatalogGroup, catalog
from shenban.product.avatars.codec import ProcessedAvatar, process_avatar


def main() -> None:
    root = Path(__file__).resolve().parents[5]
    destination = root / "frontend/public/assets/avatars/v1"
    originals = root / "docs/design/avatars/originals"
    source = catalog()
    prepared: list[tuple[CatalogAvatar, Path, ProcessedAvatar]] = []
    for group in source.groups:
        for avatar in group.avatars:
            original = originals / f"{avatar.slug}.png"
            if not original.is_file():
                original = destination / f"{avatar.slug}.png"
            image = process_avatar(original.read_bytes(), "image/png")
            prepared.append((avatar, original, image))
    originals.mkdir(parents=True, exist_ok=True)
    for avatar, original, image in prepared:
        preserved = originals / f"{avatar.slug}.png"
        if original != preserved:
            copy2(original, preserved)
        target = destination / f"{avatar.slug}.webp"
        temporary = target.with_suffix(".webp.tmp")
        temporary.write_bytes(image.payload)
        temporary.replace(target)
        print(f"{avatar.name}：{image.width}×{image.height}，{len(image.payload)}字节")
    groups: list[CatalogGroup] = []
    for group in source.groups:
        avatars = tuple(
            avatar.model_copy(update={"src": f"/assets/avatars/v1/{avatar.slug}.webp"}) for avatar in group.avatars
        )
        groups.append(group.model_copy(update={"avatars": avatars}))
    result = AvatarCatalog(schema_version=1, version="avatars-v1", groups=tuple(groups))
    manifest = destination / "catalog.json"
    temporary_manifest = manifest.with_suffix(".json.tmp")
    temporary_manifest.write_text(result.model_dump_json(by_alias=True, indent=2) + "\n")
    temporary_manifest.replace(manifest)
    for _avatar, original, _ in prepared:
        if original.parent == destination:
            original.unlink()
    print("三组九款显示资源已生成；原始图保留在docs/design/avatars/originals")


if __name__ == "__main__":
    main()
