import os
import stat
from pathlib import Path
from uuid import UUID

from shenban.product.avatars.codec import MAX_OUTPUT_BYTES
from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError


class PrivateFiles:
    def __init__(self, settings: ProductSettings) -> None:
        self.root = settings.database_path.parent / "avatars"
        if self.root.is_symlink():
            raise ProductError(503, "SERVICE_UNAVAILABLE", "头像存储目录不可用")
        self.root.mkdir(mode=0o700, parents=False, exist_ok=True)
        if not self.root.is_dir():
            raise ProductError(503, "SERVICE_UNAVAILABLE", "头像存储目录不可用")
        self.root.chmod(0o700)

    def path(self, asset_id: str) -> Path:
        value = str(UUID(asset_id))
        if value != asset_id:
            raise ProductError(422, "VALIDATION_FAILED", "头像资源标识格式不正确")
        return self.root / f"{value}.webp"

    def write(self, asset_id: str, payload: bytes) -> None:
        descriptor = os.open(self.path(asset_id), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as output:
                os.fchmod(output.fileno(), 0o600)
                output.write(payload)
                output.flush()
                os.fsync(output.fileno())
        except BaseException:
            self.remove(asset_id)
            raise

    def read(self, asset_id: str, byte_size: int) -> bytes:
        try:
            descriptor = os.open(self.path(asset_id), os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(descriptor, "rb") as source:
                metadata = os.fstat(source.fileno())
                if not stat.S_ISREG(metadata.st_mode) or metadata.st_size != byte_size:
                    raise ProductError(410, "RESOURCE_EXPIRED", "头像资源已不可用，请重新选择")
                payload = source.read(MAX_OUTPUT_BYTES + 1)
                if len(payload) != byte_size or len(payload) > MAX_OUTPUT_BYTES:
                    raise ProductError(410, "RESOURCE_EXPIRED", "头像资源已不可用，请重新选择")
                return payload
        except OSError as error:
            raise ProductError(410, "RESOURCE_EXPIRED", "头像资源已不可用，请重新选择") from error

    def remove(self, asset_id: str) -> bool:
        try:
            self.path(asset_id).unlink()
        except FileNotFoundError:
            return False
        return True
