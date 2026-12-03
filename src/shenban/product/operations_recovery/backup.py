import sqlite3
import tarfile
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from uuid import UUID, uuid4

from pydantic import AwareDatetime, TypeAdapter

from shenban.product.database import ProductSettings, connect, utc_now
from shenban.product.operations_recovery.archive import (
    BackupManifest,
    directory_sync,
    encrypt_snapshot,
    read_manifest,
    unpack_store,
)
from shenban.product.operations_recovery.config import (
    Configuration,
    Name,
    OperationsError,
    OperationsModel,
    Positive,
    Sequence,
    private_directory,
    private_file,
)
from shenban.product.operations_recovery.crypto import OpenPGP
from shenban.product.operations_recovery.ledger import (
    LedgerPosition,
    RestoreCheckpoint,
    check_store,
    lineage_lease,
    read_position,
    require_checkpoint,
)
from shenban.product.recordings.files import open_audio, storage_root
from shenban.product.recordings.repository import load_recording
from shenban.product.recovery.lease import store_lease
from shenban.product.recovery.replay import replay
from shenban.product.recovery.snapshot import copy_snapshot
from shenban.product.recovery.snapshot_media import _rewrite_recording_identities

_KNOWN_EXTERNAL_DEPENDENCIES = (
    ("product_voice_jobs", "staged = 1 OR contacted = 1 OR submitted = 1 OR result_ref IS NOT NULL"),
    ("product_voice_profiles", "1"),
    ("product_device_bindings", "1"),
    ("ops_dataset_samples", "1"),
    ("ops_training_runs", "1"),
    ("product_ops_deployments", "1"),
)


class BackupReceipt(OperationsModel):
    backup_id: UUID
    archive_name: str
    created_at: AwareDatetime
    retain_until: AwareDatetime
    encrypted_bytes: Positive
    erasure_position: LedgerPosition


class RestoreReceipt(OperationsModel):
    backup_id: UUID
    restored_database: Path
    before: LedgerPosition
    after: LedgerPosition
    applied_deletions: Sequence
    restored_at: AwareDatetime


def require_local_scope(product: ProductSettings) -> None:
    path = private_file(product.database_path)
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as conn:
        conn.execute("BEGIN")
        for table, condition in _KNOWN_EXTERNAL_DEPENDENCIES:
            exists = conn.execute("SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = ?", (table,)).fetchone()
            if (
                exists is not None
                and conn.execute(f"SELECT 1 FROM {table} WHERE {condition} LIMIT 1").fetchone() is not None
            ):
                raise OperationsError(f"{table} 含待接入独立恢复和删除校验的资源")


def rebind_media(product: ProductSettings) -> None:
    with connect(product) as conn:
        conn.execute("BEGIN IMMEDIATE")
        identities: list[tuple[int, int, int, str]] = []
        for (identifier,) in conn.execute("SELECT recording_id FROM product_recordings"):
            row = load_recording(conn, identifier)
            path = storage_root(product) / f"{UUID(identifier)}.wav"
            try:
                resource = open_audio(path)
            except FileNotFoundError:
                if row.view.status == "deleted":
                    continue
                raise OperationsError("签名归档缺少登记的录音") from None
            try:
                observed = resource.validate()
                if observed.st_size != row.view.byte_size:
                    raise OperationsError("签名录音的长度与资料库登记不一致")
                identities.append((observed.st_dev, observed.st_ino, observed.st_mtime_ns, identifier))
            finally:
                resource.close()
        _rewrite_recording_identities(conn, identities)


def revoke_old_sessions(product: ProductSettings) -> None:
    with connect(product) as conn:
        conn.execute("BEGIN IMMEDIATE")
        now = utc_now().timestamp()
        conn.execute("UPDATE identity_sessions SET revoked_at = ? WHERE revoked_at IS NULL", (now,))
        conn.execute("UPDATE identity_credentials SET used_at = ? WHERE used_at IS NULL", (now,))


@contextmanager
def operation_directory(root: Path, prefix: str) -> Iterator[Path]:
    with TemporaryDirectory(dir=private_directory(root), prefix=prefix) as work:
        directory = Path(work) / "store"
        directory.mkdir(mode=0o700)
        yield directory


def backup(config: Configuration) -> BackupReceipt:
    config.require_approved()
    config.backup_policy.approval.require_current(utc_now())
    target_directory = private_directory(config.locations.backup_directory)
    product = config.product()
    identifier = uuid4()
    name = f"{identifier}.gpg"
    with lineage_lease(config), store_lease(product, offline=True):
        before = read_position(config)
        if check_store(product, recovered=True) != before:
            raise OperationsError("业务库尚未达到独立删除清单的当前序号")
        require_local_scope(product)
        with operation_directory(config.locations.scratch_directory, ".snapshot-") as directory:
            staged = config.product(directory / product.database_path.name)
            copy_snapshot(product, staged)
            if check_store(staged, recovered=False) != before:
                raise OperationsError("新快照与备份前的删除清单检查点不一致")
            taken = utc_now()
            manifest = BackupManifest(
                backup_id=identifier,
                instance=config.service.instance,
                environment=config.service.environment,
                region=config.service.region,
                release=config.service.release,
                dependency_lock_reference=config.service.dependency_lock_reference,
                created_at=taken,
                retain_until=taken + timedelta(seconds=config.backup_policy.retention_seconds),
                database_name=product.database_path.name,
                erasure_position=before,
            )

            def authorize_publication() -> None:
                config.require_approved()
                config.backup_policy.approval.require_current(utc_now())
                if read_position(config) != before:
                    raise OperationsError("备份期间权威删除清单已有变化，请重新备份")

            size = encrypt_snapshot(config, staged, manifest, target_directory / name, authorize_publication)
    return BackupReceipt(
        backup_id=identifier,
        archive_name=name,
        created_at=manifest.created_at,
        retain_until=manifest.retain_until,
        encrypted_bytes=size,
        erasure_position=manifest.erasure_position,
    )


def validate_manifest(
    config: Configuration,
    identifier: UUID,
    manifest: BackupManifest,
    expected: LedgerPosition,
) -> None:
    valid_until = min(
        manifest.retain_until, manifest.created_at + timedelta(seconds=config.backup_policy.retention_seconds)
    )
    if not manifest.created_at <= utc_now() < valid_until:
        raise OperationsError("备份不在批准的恢复期限内")
    if (
        manifest.backup_id,
        manifest.instance,
        manifest.environment,
        manifest.region,
        manifest.release,
        manifest.dependency_lock_reference,
        manifest.database_name,
    ) != (
        identifier,
        config.service.instance,
        config.service.environment,
        config.service.region,
        config.service.release,
        config.service.dependency_lock_reference,
        config.locations.database.name,
    ):
        raise OperationsError("备份来源、地区、依赖或发布版本与批准配置不一致")
    saved = manifest.erasure_position
    if (
        saved.lineage != expected.lineage
        or saved.sequence > expected.sequence
        or (saved.sequence == expected.sequence and saved.last_event_id != expected.last_event_id)
    ):
        raise OperationsError("备份的删除清单沿革或序号不属于当前权威清单")


def restore(config: Configuration, identifier: UUID, target_name: str, checkpoint: RestoreCheckpoint) -> RestoreReceipt:
    config.require_approved()
    config.backup_policy.approval.require_current(utc_now())
    target_name = TypeAdapter(Name).validate_python(target_name, strict=True)
    target = private_directory(config.locations.restore_directory) / target_name
    bundle = private_file(private_directory(config.locations.backup_directory) / f"{identifier}.gpg")
    scratch = private_directory(config.locations.scratch_directory)
    crypto = OpenPGP(config)
    with lineage_lease(config):
        if target.exists() or target.is_symlink():
            raise OperationsError("恢复目标必须是新的独立目录")
        expected = require_checkpoint(config, checkpoint)
        with operation_directory(target.parent, ".restore-") as directory:
            staged = config.product(directory / config.locations.database.name)
            with bundle.open("rb") as encrypted, TemporaryFile(dir=scratch) as plaintext:
                crypto.decrypt(encrypted, plaintext)
                with tarfile.open(mode="r:", fileobj=plaintext) as archive:
                    manifest = read_manifest(archive)
                    validate_manifest(config, identifier, manifest, expected)
                    unpack_store(archive, staged, config)
            before = check_store(staged, recovered=False)
            if before != manifest.erasure_position or require_checkpoint(config, checkpoint) != expected:
                raise OperationsError("解密后的资料库或权威删除清单与签名回执不一致")
            require_local_scope(staged)
            rebind_media(staged)
            applied = replay(staged)
            revoke_old_sessions(staged)
            verified = check_store(staged, recovered=True)
            if verified != expected or require_checkpoint(config, checkpoint) != expected:
                raise OperationsError("恢复后的删除清单尚未确认，无可发布的恢复结果")
            config.require_approved()
            config.backup_policy.approval.require_current(utc_now())
            if target.exists() or target.is_symlink():
                raise OperationsError("恢复目标已被占用")
            directory_sync(directory)
            directory.rename(target)
            directory_sync(target.parent)
    return RestoreReceipt(
        backup_id=identifier,
        restored_database=target / config.locations.database.name,
        before=before,
        after=verified,
        applied_deletions=applied,
        restored_at=utc_now(),
    )
