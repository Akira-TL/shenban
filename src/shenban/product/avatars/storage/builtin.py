import os
import stat
from io import BytesIO
from pathlib import PurePosixPath

from PIL import Image, UnidentifiedImageError

from shenban.product.avatars.catalog import CATALOG_PATH, builtin
from shenban.product.avatars.codec import AVATAR_SIZE, MAX_OUTPUT_BYTES, inspect_image
from shenban.product.errors import ProductError


def read_builtin(asset_id: str) -> bytes | None:
    value = builtin(asset_id)
    if value is None:
        return None
    path = CATALOG_PATH.parent / PurePosixPath(value.src).name
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(descriptor, "rb") as source:
            metadata = os.fstat(source.fileno())
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > MAX_OUTPUT_BYTES:
                raise ValueError("头像派生资源大小不符")
            payload = source.read(MAX_OUTPUT_BYTES + 1)
        if len(payload) > MAX_OUTPUT_BYTES:
            raise ValueError("头像派生资源过大")
        with Image.open(BytesIO(payload), formats=("WEBP",)) as image:
            inspect_image(image, "WEBP")
            if image.size != (AVATAR_SIZE, AVATAR_SIZE):
                raise ValueError("头像派生资源尺寸不符")
            image.load()
            image.verify()
        return payload
    except (
        OSError,
        ValueError,
        SyntaxError,
        UnidentifiedImageError,
        Image.DecompressionBombError,
        ProductError,
    ) as error:
        raise ProductError(503, "SERVICE_UNAVAILABLE", "此头像显示资源尚不可用，请稍后重试") from error
