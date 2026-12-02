import os
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from shenban.product.database import ProductSettings, connect
from shenban.product.recordings.files import private_directory
from shenban.product.recovery.lease import store_lease
from shenban.product.recovery.ledger import (
    RecoveryError,
    attach,
    require_current,
    require_synthetic_store,
    stage_restore,
)
from shenban.product.recovery.snapshot_media import copy_media


def copy_snapshot(settings: ProductSettings, staged: ProductSettings) -> None:
    with connect(settings) as source:
        attach(source, settings)
        source.execute("BEGIN")
        require_current(source)
        require_synthetic_store(source)
        with connect(staged) as destination:
            destination.execute("PRAGMA synchronous=EXTRA")
            source.backup(destination)
            destination.execute("BEGIN IMMEDIATE")
            stage_restore(destination)
            copy_media(source, destination, settings, staged)


def snapshot(settings: ProductSettings, destination: Path) -> None:
    if not settings.allow_synthetic_data:
        raise RecoveryError("本地备份只接受已明确启用的合成资料环境")
    destination = destination.absolute()
    source_root = settings.database_path.parent.resolve()
    if destination.parent.resolve() != destination.parent or destination.is_relative_to(source_root):
        raise RecoveryError("备份须写入运行目录以外的独立私有位置")
    if destination.exists() or destination.is_symlink():
        raise RecoveryError("备份目标目录已经存在")
    with store_lease(settings, offline=True):
        with TemporaryDirectory(prefix=".shenban-snapshot-", dir=destination.parent) as work:
            directory = Path(work) / "backup"
            directory.mkdir(mode=0o700)
            staged = replace(settings, database_path=directory / settings.database_path.name)
            copy_snapshot(settings, staged)
            descriptor = private_directory(directory)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            if destination.exists() or destination.is_symlink():
                raise RecoveryError("备份目标目录已经存在")
            directory.rename(destination)
            parent = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
            try:
                os.fsync(parent)
            finally:
                os.close(parent)
