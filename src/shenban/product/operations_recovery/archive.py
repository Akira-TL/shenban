import io
import os
import shutil
import tarfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory, TemporaryFile
from typing import BinaryIO, Literal
from uuid import UUID

from pydantic import AwareDatetime

from shenban.product.adaptation.process import storage_root as adaptation_root
from shenban.product.contents.storage import object_root as content_root
from shenban.product.database import ProductSettings
from shenban.product.operations_recovery.config import (
    Configuration,
    Name,
    OperationsError,
    OperationsModel,
    Reference,
    private_directory,
    private_file,
)
from shenban.product.operations_recovery.crypto import OpenPGP
from shenban.product.operations_recovery.ledger import LedgerPosition
from shenban.product.recordings.files import storage_root as recording_root

MANIFEST_NAME = "manifest.json"
MANIFEST_LIMIT = 16 * 1024


class BackupManifest(OperationsModel):
    format_version: Literal[1] = 1
    backup_id: UUID
    instance: Name
    environment: Literal["synthetic_rehearsal"]
    region: Reference
    release: Reference
    dependency_lock_reference: Reference
    created_at: AwareDatetime
    retain_until: AwareDatetime
    database_name: Name
    erasure_position: LedgerPosition


def media_roots(product: ProductSettings) -> frozenset[str]:
    return frozenset(
        ("avatars", adaptation_root(product).name, content_root(product).name, recording_root(product).name)
    )


def archive_files(product: ProductSettings, config: Configuration) -> tuple[Path, ...]:
    base = private_directory(product.database_path.parent)
    media = media_roots(product)
    leaves = frozenset((product.database_path.name, "local-invitation-key"))
    result: list[Path] = []
    total_size = 0
    for directory, folders, files in os.walk(base, followlinks=False):
        root = Path(directory)
        folders.sort()
        files.sort()
        for name in folders:
            path = private_directory(root / name)
            if root == base and name not in media:
                raise OperationsError("快照包含未登记的本地媒体目录")
            result.append(path)
        for name in files:
            path = private_file(root / name)
            if root == base and name not in leaves:
                raise OperationsError("快照包含未登记的本地文件")
            total_size += path.stat().st_size
            result.append(path)
        if (
            len(result) + 1 > config.backup_policy.maximum_members
            or total_size > config.backup_policy.maximum_archive_bytes
        ):
            raise OperationsError("快照文件数或字节数超出批准容量")
    if product.database_path not in result:
        raise OperationsError("快照缺少应用资料库")
    return tuple(result)


def safe_member(name: str) -> PurePosixPath:
    value = PurePosixPath(name)
    if (
        value.is_absolute()
        or not value.parts
        or value.as_posix() != name
        or any(part in (".", "..") for part in value.parts)
        or any(not char.isprintable() or char == "\\" for char in name)
    ):
        raise OperationsError("备份包含无法安全定位的归档条目")
    return value


def write_tar(target: BinaryIO, product: ProductSettings, manifest: BackupManifest, config: Configuration) -> None:
    files = archive_files(product, config)
    metadata = manifest.model_dump_json(by_alias=True).encode("utf-8")
    if len(metadata) > MANIFEST_LIMIT:
        raise OperationsError("归档清单超出可核对的大小")
    with tarfile.open(mode="w", fileobj=target) as archive:
        header = tarfile.TarInfo(MANIFEST_NAME)
        header.mode, header.size = 0o600, len(metadata)
        archive.addfile(header, io.BytesIO(metadata))
        for item in files:
            name = item.relative_to(product.database_path.parent).as_posix()
            safe_member(name)
            header = tarfile.TarInfo(f"store/{name}")
            if item.is_dir():
                header.type, header.mode = tarfile.DIRTYPE, 0o700
                archive.addfile(header)
            else:
                header.mode, header.size = 0o600, item.stat().st_size
                with item.open("rb") as content:
                    archive.addfile(header, content)
    if not 0 < target.tell() <= config.backup_policy.maximum_archive_bytes:
        raise OperationsError("归档总大小超出批准容量")
    target.seek(0)


def read_manifest(archive: tarfile.TarFile) -> BackupManifest:
    entry = archive.next()
    if entry is None or entry.name != MANIFEST_NAME or not entry.isreg() or not 0 < entry.size <= MANIFEST_LIMIT:
        raise OperationsError("备份缺少有界的签名归档清单")
    content = archive.extractfile(entry)
    if content is None:
        raise OperationsError("签名归档清单无法读取")
    with content:
        return BackupManifest.model_validate_json(content.read(MANIFEST_LIMIT + 1), strict=True)


def unpack_store(archive: tarfile.TarFile, product: ProductSettings, config: Configuration) -> None:
    base = private_directory(product.database_path.parent)
    media = media_roots(product)
    top_files = frozenset((product.database_path.name, "local-invitation-key"))
    seen: set[PurePosixPath] = set()
    total_size = 0
    while (entry := archive.next()) is not None:
        name = safe_member(entry.name)
        if name in seen or len(seen) + 2 > config.backup_policy.maximum_members:
            raise OperationsError("备份中有重复条目或文件数超出批准容量")
        seen.add(name)
        if len(name.parts) < 2 or name.parts[0] != "store" or name.parts[1] not in media | top_files:
            raise OperationsError("备份包含批准范围之外的资料路径")
        if name.parts[1] in top_files and (len(name.parts) != 2 or not entry.isreg()):
            raise OperationsError("资料库或本机密钥条目的类型无效")
        if name.parts[1] in media and len(name.parts) == 2 and not entry.isdir():
            raise OperationsError("备份中的本地媒体目录类型无效")
        target = base.joinpath(*name.parts[1:])
        private_directory(target.parent)
        if entry.isdir():
            target.mkdir(mode=0o700)
            continue
        if not entry.isreg() or entry.size < 0 or entry.sparse is not None:
            raise OperationsError("备份仅允许普通文件和目录")
        total_size += entry.size
        if total_size > config.backup_policy.maximum_archive_bytes:
            raise OperationsError("恢复内容超出批准容量")
        content = archive.extractfile(entry)
        if content is None:
            raise OperationsError("媒体文件无法从已签名归档读取")
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        with content, os.fdopen(fd, "wb") as output:
            shutil.copyfileobj(content, output)
            if output.tell() != entry.size:
                raise OperationsError("恢复文件长度与签名归档清单不一致")
            output.flush()
            os.fsync(output.fileno())
    private_file(product.database_path)


def directory_sync(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def encrypt_snapshot(
    config: Configuration,
    product: ProductSettings,
    manifest: BackupManifest,
    target: Path,
    authorize_publication: Callable[[], None],
) -> int:
    private_directory(target.parent)
    scratch = private_directory(config.locations.scratch_directory)
    crypto = OpenPGP(config)
    with TemporaryFile(dir=scratch) as plaintext, TemporaryDirectory(prefix=".encrypt-", dir=target.parent) as tmp:
        write_tar(plaintext, product, manifest, config)
        artifact = Path(tmp) / "sealed.gpg"
        fd = os.open(artifact, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
        with os.fdopen(fd, "wb") as output:
            crypto.encrypt(plaintext, output)
            size = os.fstat(output.fileno()).st_size
        authorize_publication()
        os.link(artifact, target, follow_symlinks=False)
        artifact.unlink()
        directory_sync(target.parent)
    return size
