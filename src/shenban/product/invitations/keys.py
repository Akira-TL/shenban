import base64
import hashlib
import hmac
import os
import re
import secrets
import stat
import tempfile
from pathlib import Path
from typing import Literal

from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError


class InvitationKeys:
    def __init__(self, settings: ProductSettings, *, data_origin: Literal["synthetic", "real"]) -> None:
        self.settings = settings
        self.data_origin = data_origin
        self._key: bytes | None = None

    @staticmethod
    def unavailable() -> ProductError:
        return ProductError(503, "SERVICE_UNAVAILABLE", "当前邀请服务不可用，请联系管理员")

    @staticmethod
    def decode(value: str) -> bytes:
        if re.fullmatch(r"[0-9a-fA-F]{64}", value) is None:
            raise InvitationKeys.unavailable()
        return bytes.fromhex(value)

    def key(self) -> bytes:
        if self.data_origin == "synthetic" and not self.settings.allow_synthetic_data:
            raise self.unavailable()
        if self._key is not None:
            return self._key
        if self.settings.invitation_signing_key is not None:
            self._key = self.decode(self.settings.invitation_signing_key)
            return self._key
        if self.data_origin != "synthetic" or not self.settings.allow_synthetic_data:
            raise self.unavailable()
        target = self.settings.database_path.parent / "local-invitation-key"
        temporary: Path | None = None
        try:
            if not target.exists():
                descriptor, name = tempfile.mkstemp(prefix=".invitation-key-", dir=target.parent)
                temporary = Path(name)
                with os.fdopen(descriptor, "w") as stream:
                    stream.write(secrets.token_hex(32) + "\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                try:
                    os.link(temporary, target, follow_symlinks=False)
                except FileExistsError:
                    pass
            descriptor = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(descriptor, "r") as stream:
                metadata = os.fstat(stream.fileno())
                if (
                    not stat.S_ISREG(metadata.st_mode)
                    or stat.S_IMODE(metadata.st_mode) & 0o077
                    or metadata.st_size > 4096
                ):
                    raise self.unavailable()
                self._key = self.decode(stream.read(4096).strip())
                return self._key
        except (OSError, ValueError):
            raise self.unavailable() from None
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def recipient(self, org_id: str, contact: str) -> str:
        payload = f"invitation-recipient-v1\0{self.data_origin}\0{org_id}\0{contact}".encode()
        return hmac.digest(self.key(), payload, "sha256").hex()

    def request(self, payload: str) -> str:
        message = f"invitation-request-v1\0{self.data_origin}\0{payload}".encode()
        return hmac.digest(self.key(), message, "sha256").hex()

    def token(self, invitation_id: str) -> str:
        value = hmac.digest(self.key(), f"invitation-token-v1\0{self.data_origin}\0{invitation_id}".encode(), "sha256")
        return base64.urlsafe_b64encode(value).decode().rstrip("=")

    @staticmethod
    def token_digest(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()
