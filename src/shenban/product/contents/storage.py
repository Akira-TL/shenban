import hashlib
import os
import stat
import tempfile
import wave
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from shenban.product.contents.models import Mime, StoredAsset
from shenban.product.database import ProductSettings

MEDIA_LIMIT = 32 * 1024 * 1024


def object_root(settings: ProductSettings) -> Path:
    return settings.database_path.absolute().parent / "content-media"


def read_file(path: Path, limit: int) -> bytes:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise ValueError("文件为空、格式不受支持或超出本地导入大小限制")
        payload = handle.read(limit + 1)
        if len(payload) != info.st_size:
            raise ValueError("读取时文件发生了变化")
        return payload


def package_file(root: Path, name: str, limit: int) -> bytes:
    part = Path(name)
    if not part.parts or part.is_absolute() or ".." in part.parts:
        raise ValueError("资料必须位于本次导入目录内")
    path = root.resolve() / part
    if path.resolve() != path:
        raise ValueError("资料文件必须直接位于交付目录内")
    return read_file(path, limit)


def validate_media(payload: bytes, mime: Mime) -> None:
    try:
        if mime == "audio/wav":
            with wave.open(BytesIO(payload)) as audio:
                frames = audio.getnframes()
                frame_size = audio.getsampwidth() * audio.getnchannels()
                if (
                    frames < 1
                    or audio.getframerate() < 1
                    or frames * frame_size > len(payload)
                    or len(audio.readframes(frames)) != frames * frame_size
                ):
                    raise ValueError("配音或示范音缺少完整音频帧")
        else:
            with Image.open(BytesIO(payload), formats=("PNG", "JPEG", "WEBP")) as picture:
                if Image.MIME.get(picture.format or "") != mime or picture.width * picture.height > 24_000_000:
                    raise ValueError("图片格式或尺寸与可交付资产不符")
                picture.load()
    except (EOFError, wave.Error, UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
        raise ValueError("示范音、配音或图片不能按声明格式解码") from error


def install_object(root: Path, asset: StoredAsset, payload: bytes) -> None:
    root.mkdir(mode=0o700, exist_ok=True)
    if root.is_symlink():
        raise ValueError("内容对象目录不能是符号链接")
    destination = root / asset.sha256
    if available(root, asset):
        return
    with tempfile.TemporaryDirectory(dir=root) as staging:
        staged = Path(staging) / "media"
        with staged.open("xb") as out:
            os.fchmod(out.fileno(), 0o600)
            out.write(payload)
            out.flush()
            os.fsync(out.fileno())
        os.replace(staged, destination)


def verified_bytes(root: Path, asset: StoredAsset) -> bytes:
    if root.is_symlink():
        raise ValueError("内容对象位置已变化")
    payload = read_file(root / asset.sha256, asset.byte_size)
    if len(payload) != asset.byte_size or hashlib.sha256(payload).hexdigest() != asset.sha256:
        raise ValueError("媒体与该内容版本的审核快照不符")
    return payload


@lru_cache(maxsize=4096)
def _verified_object(root: Path, digest: str, size: int, stamp: tuple[int, int, int]) -> bool:
    payload = read_file(root / digest, size)
    return len(payload) == size and hashlib.sha256(payload).hexdigest() == digest


def available(root: Path, asset: StoredAsset) -> bool:
    try:
        if root.is_symlink():
            return False
        info = (root / asset.sha256).lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size != asset.byte_size:
            return False
        stamp = (info.st_dev, info.st_ino, info.st_ctime_ns)
        return _verified_object(root, asset.sha256, asset.byte_size, stamp)
    except (OSError, ValueError):
        return False
