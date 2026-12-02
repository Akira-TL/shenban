import os
import pwd
import socket
import stat
import struct
from pathlib import Path
from time import monotonic

from shenban.product.errors import ProductError


def unavailable() -> ProductError:
    return ProductError(503, "SCANNER_UNAVAILABLE", "录音安全扫描暂时不可用，请稍后再试", retryable=True)


def scanner_path() -> str:
    path = os.environ.get("SHENBAN_RECORDING_CLAMD_SOCKET", "")
    if not path or not Path(path).is_absolute():
        raise unavailable()
    return path


def connect_scanner(path: str) -> socket.socket:
    allowed = {0, os.geteuid()}
    try:
        allowed.add(pwd.getpwnam("clamav").pw_uid)
    except KeyError:
        pass
    info = os.stat(path, follow_symlinks=False)
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid not in allowed:
        raise unavailable()
    channel = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        channel.settimeout(10)
        channel.connect(path)
        _, uid, _ = struct.unpack(
            "3i", channel.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        )
        if uid not in allowed:
            raise unavailable()
        return channel
    except BaseException:
        channel.close()
        raise


def scan(payload: bytes) -> None:
    path = scanner_path()
    try:
        with connect_scanner(path) as channel:
            deadline = monotonic() + 10
            channel.sendall(b"zINSTREAM\0")
            for offset in range(0, len(payload), 65536):
                chunk = payload[offset : offset + 65536]
                channel.sendall(struct.pack("!I", len(chunk)) + chunk)
            channel.sendall(bytes(4))
            reply = bytearray()
            while len(reply) < 1024:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise unavailable()
                channel.settimeout(remaining)
                chunk = channel.recv(1024 - len(reply))
                if not chunk:
                    raise unavailable()
                reply.extend(chunk)
                if b"\0" in reply:
                    break
            if not reply.endswith(b"\0") or reply.count(b"\0") != 1:
                raise unavailable()
            reply.pop()
    except OSError:
        raise unavailable() from None
    if reply == b"stream: OK":
        return
    if reply.startswith(b"stream: ") and reply.endswith(b" FOUND"):
        raise ProductError(422, "MEDIA_REJECTED", "安全扫描拒绝了这份录音")
    raise unavailable()
