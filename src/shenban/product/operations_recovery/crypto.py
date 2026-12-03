import os
import subprocess
from pathlib import Path
from typing import BinaryIO

from shenban.product.operations_recovery.config import Configuration, OperationsError, actual_path, private_directory

_STATUS = b"[GNUPG:] "
_REJECTED = frozenset(
    (
        "BADMDC",
        "BADSIG",
        "DECRYPTION_FAILED",
        "ERRSIG",
        "EXPKEYSIG",
        "EXPSIG",
        "FAILURE",
        "KEYREVOKED",
        "NODATA",
        "NO_PUBKEY",
        "NO_SECKEY",
        "REVKEYSIG",
    )
)


class OpenPGP:
    def __init__(self, config: Configuration) -> None:
        self.policy = config.backup_policy
        self.home = private_directory(config.locations.gnupg_home)
        self.binary = actual_path(config.locations.gnupg_executable)
        if not self.binary.is_file() or not os.access(self.binary, os.X_OK):
            raise OperationsError("缺少已批准的 GnuPG 可执行文件")

    def _run(self, arguments: tuple[str, ...], source: BinaryIO, target: BinaryIO) -> list[tuple[str, ...]]:
        command = (
            str(self.binary),
            "--no-options",
            "--homedir",
            str(self.home),
            "--batch",
            "--no-tty",
            "--pinentry-mode",
            "error",
            "--no-auto-key-retrieve",
            "--auto-key-locate",
            "clear",
            "--max-output",
            str(self.policy.maximum_archive_bytes),
            "--status-fd",
            "2",
            "--output",
            "-",
            *arguments,
        )
        try:
            executed = subprocess.run(
                command,
                stdin=source,
                stdout=target,
                stderr=subprocess.PIPE,
                check=False,
                env={"HOME": str(self.home), "PATH": os.defpath, "LC_ALL": "C"},
                timeout=self.policy.crypto_timeout_seconds,
            )
        except subprocess.TimeoutExpired:
            raise OperationsError("密钥操作超时，备份或恢复尚未完成") from None
        statuses = [
            tuple(line.removeprefix(_STATUS).decode("ascii", errors="replace").split())
            for line in executed.stderr.splitlines()
            if line.startswith(_STATUS)
        ]
        if executed.returncode or any(parts and parts[0] in _REJECTED for parts in statuses):
            raise OperationsError("GnuPG 未返回有效的加密、签名或解密回执")
        target.flush()
        size = os.fstat(target.fileno()).st_size
        if not 0 < size <= self.policy.maximum_archive_bytes:
            raise OperationsError("密钥操作输出超出已批准的归档大小")
        return statuses

    @staticmethod
    def _payload(statuses: list[tuple[str, ...]], code: str) -> tuple[str, ...]:
        rows = [parts[1:] for parts in statuses if parts and parts[0] == code]
        if len(rows) != 1:
            raise OperationsError("密钥操作的回执不完整或无法唯一核对")
        return rows[0]

    @staticmethod
    def _aes_with_integrity(parameters: tuple[str, ...]) -> bool:
        return (
            len(parameters) >= 2
            and parameters[1] == "9"
            and (
                parameters[0] == "2" or (len(parameters) >= 3 and parameters[2].isdecimal() and int(parameters[2]) > 0)
            )
        )

    def encrypt(self, source: BinaryIO, target: BinaryIO) -> None:
        statuses = self._run(
            (
                "--trust-model",
                "always",
                "--recipient",
                f"{self.policy.recipient_fingerprint}!",
                "--local-user",
                f"{self.policy.signer_fingerprint}!",
                "--cipher-algo",
                "AES256",
                "--digest-algo",
                "SHA256",
                "--compress-algo",
                "none",
                "--sign",
                "--encrypt",
            ),
            source,
            target,
        )
        signature = self._payload(statuses, "SIG_CREATED")
        encryption = self._payload(statuses, "BEGIN_ENCRYPTION")
        self._payload(statuses, "END_ENCRYPTION")
        if len(signature) != 6 or signature[-1] != self.policy.signer_fingerprint or signature[2] != "8":
            raise OperationsError("备份签名密钥或摘要算法与批准配置不一致")
        if not self._aes_with_integrity(encryption):
            raise OperationsError("备份没有使用获准的加密算法及完整性保护")
        os.fsync(target.fileno())

    def decrypt(self, source: BinaryIO, target: BinaryIO) -> None:
        size = os.fstat(source.fileno()).st_size
        if not 0 < size <= self.policy.maximum_archive_bytes:
            raise OperationsError("加密备份大小超出批准范围")
        statuses = self._run(("--decrypt",), source, target)
        signature = self._payload(statuses, "VALIDSIG")
        key = self._payload(statuses, "DECRYPTION_KEY")
        encryption = self._payload(statuses, "DECRYPTION_INFO")
        self._payload(statuses, "DECRYPTION_OKAY")
        self._payload(statuses, "END_DECRYPTION")
        if (
            len(signature) < 9
            or signature[0] != self.policy.signer_fingerprint
            or signature[7] != "8"
            or not key
            or key[0] != self.policy.recipient_fingerprint
            or not self._aes_with_integrity(encryption)
        ):
            raise OperationsError("密钥身份、签名摘要或加密算法与批准配置不一致")
        target.seek(0)
