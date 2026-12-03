import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from typing import BinaryIO, Literal

from PIL import Image

from shenban.product.rewards.policy import Asset

MediaType = Literal["image/png", "image/webp"]
ASSET_LIMIT = 5 * 1024 * 1024


@contextmanager
def open_asset(root: Path | None, asset: Asset) -> Iterator[tuple[BinaryIO, MediaType] | None]:
    if root is None:
        yield None
        return
    try:
        flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK
        stream = os.fdopen(os.open(root / asset.filename, flags), "rb")
    except OSError:
        yield None
        return
    with stream:
        yield identify(stream, asset)


def identify(stream: BinaryIO, asset: Asset) -> tuple[BinaryIO, MediaType] | None:
    info = os.fstat(stream.fileno())
    if not stat.S_ISREG(info.st_mode) or not 12 < info.st_size <= ASSET_LIMIT:
        return None
    header = stream.read(12)
    stream.seek(0)
    if asset.filename.endswith(".png") and header.startswith(b"\x89PNG\r\n\x1a\n"):
        return stream, "image/png"
    if asset.filename.endswith(".webp") and header.startswith(b"RIFF") and header[8:12] == b"WEBP":
        return stream, "image/webp"
    return None


def asset_available(root: Path | None, asset: Asset) -> bool:
    with open_asset(root, asset) as result:
        return result is not None


def read_asset(root: Path | None, asset: Asset) -> tuple[bytes, MediaType] | None:
    with open_asset(root, asset) as opened:
        if opened is None:
            return None
        stream, kind = opened
        content = stream.read(ASSET_LIMIT + 1)
        if len(content) > ASSET_LIMIT:
            return None
        try:
            with Image.open(BytesIO(content), formats=["PNG" if kind == "image/png" else "WEBP"]) as image:
                if image.width * image.height > 12_000_000 or getattr(image, "n_frames", 1) != 1:
                    return None
                image.load()
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            return None
        return content, kind
