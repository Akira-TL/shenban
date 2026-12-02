import fcntl
import os
import re
import shutil
import sqlite3
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from uuid import UUID

from shenban.product.adaptation.process import run_lock
from shenban.product.adaptation.process import storage_root as adaptation_root
from shenban.product.contents.storage import object_root as content_root
from shenban.product.database import ProductSettings
from shenban.product.recordings.files import open_audio, private_directory
from shenban.product.recordings.files import storage_root as recording_root
from shenban.product.recordings.models import RecordingRecord
from shenban.product.recordings.repository import load_recording
from shenban.product.recovery.ledger import RecoveryError


def _copy_file(
    original: Path, staged: Path, *, optional: bool = False, record: RecordingRecord | None = None
) -> os.stat_result | None:
    try:
        source = open_audio(original)
    except FileNotFoundError:
        if optional:
            return None
        raise
    with ExitStack() as files:
        files.callback(source.close)
        before = source.validate(record)
        destination = open_audio(staged, create=True, create_directory=True)
        files.callback(destination.close)
        try:
            with (
                os.fdopen(source.descriptor, "rb", closefd=False) as reader,
                os.fdopen(destination.descriptor, "wb", closefd=False) as writer,
            ):
                shutil.copyfileobj(reader, writer)
            after = source.validate(record)
            if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                after.st_size,
                after.st_mtime_ns,
                after.st_ctime_ns,
            ):
                raise RecoveryError("源文件在复制期间发生变化")
            os.fsync(destination.descriptor)
            copied = destination.validate()
            if copied.st_size != before.st_size:
                raise RecoveryError("未能完整复制快照文件")
            os.fsync(destination.directory)
            return copied
        except BaseException:
            destination.discard()
            raise


def _copy_recordings(source: sqlite3.Connection, original: Path, staged: Path) -> list[tuple[int, int, int, str]]:
    identities: list[tuple[int, int, int, str]] = []
    for (identifier,) in source.execute("SELECT recording_id FROM main.product_recordings"):
        record = load_recording(source, identifier)
        name = f"{UUID(identifier)}.wav"
        copied = _copy_file(original / name, staged / name, optional=record.view.status == "deleted", record=record)
        if copied is not None:
            identities.append((copied.st_dev, copied.st_ino, copied.st_mtime_ns, identifier))
    for (identifier,) in source.execute(
        "SELECT intent.recording_id FROM main.recording_publish_intents AS intent "
        "LEFT JOIN main.product_recordings AS recorded USING (recording_id) WHERE recorded.recording_id IS NULL"
    ):
        name = f"{UUID(identifier)}.wav"
        _copy_file(original / name, staged / name, optional=True)
    return identities


def _rewrite_recording_identities(destination: sqlite3.Connection, identities: list[tuple[int, int, int, str]]) -> None:
    if not identities:
        return
    trigger = destination.execute(
        "SELECT sql FROM main.sqlite_schema WHERE type='trigger' AND tbl_name='product_recordings' "
        "AND name='product_recording_core_immutable'"
    ).fetchone()
    if trigger is None or not trigger[0]:
        raise RecoveryError("目标快照缺少录音不可变触发器")
    destination.execute("SAVEPOINT snapshot_recording_identity")
    try:
        destination.execute("DROP TRIGGER main.product_recording_core_immutable")
        updated = destination.executemany(
            "UPDATE main.product_recordings SET file_device=?,file_inode=?,file_modified_ns=? WHERE recording_id=?",
            identities,
        )
        if updated.rowcount != len(identities):
            raise RecoveryError("目标快照缺少已复制文件对应的录音登记")
        destination.execute(trigger[0])
    except BaseException:
        if destination.in_transaction:
            destination.execute("ROLLBACK TO snapshot_recording_identity")
            destination.execute("RELEASE snapshot_recording_identity")
        raise
    destination.execute("RELEASE snapshot_recording_identity")


@contextmanager
def _existing_directory(path: Path) -> Iterator[int | None]:
    try:
        descriptor = private_directory(path)
    except FileNotFoundError:
        yield None
        return
    try:
        yield descriptor
    finally:
        os.close(descriptor)


def _copy_tree(original: Path, staged: Path, source: int) -> None:
    destination = private_directory(staged, create=True)
    try:
        with os.scandir(source) as entries:
            for entry in entries:
                if entry.name in ("logs", "worker.lock") or entry.name.endswith(".log"):
                    continue
                start, end = original / entry.name, staged / entry.name
                if entry.is_dir(follow_symlinks=False):
                    child = private_directory(start)
                    try:
                        _copy_tree(start, end, child)
                    finally:
                        os.close(child)
                else:
                    _copy_file(start, end)
        os.fsync(destination)
    finally:
        os.close(destination)


def _copy_adaptations(connection: sqlite3.Connection, original: Path, staged: Path) -> None:
    with _existing_directory(original) as source, ExitStack() as files:
        if source is None:
            return
        try:
            worker = open_audio(original / "worker.lock")
        except FileNotFoundError:
            pass
        else:
            files.callback(worker.close)
            try:
                fcntl.flock(worker.descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RecoveryError("个人适配工作进程仍占用源目录") from None
        destination = private_directory(staged, create=True)
        files.callback(os.close, destination)
        jobs = {row[0] for row in connection.execute("SELECT job_id FROM product_adaptation_jobs")}
        with os.scandir(source) as entries:
            for entry in entries:
                if not entry.name.startswith("run-"):
                    continue
                identifier = entry.name[4:40]
                if identifier not in jobs:
                    continue
                if entry.name != f"run-{UUID(identifier)}-{UUID(entry.name[41:])}":
                    raise RecoveryError("个人适配目录与任务编号不符")
                start = original / entry.name
                with run_lock(start) as run:
                    if run is None:
                        raise RecoveryError("个人适配运行目录仍在使用")
                    _copy_tree(start, staged / entry.name, run)
        os.fsync(destination)


def _copy_avatars(connection: sqlite3.Connection, original: Path, staged: Path) -> None:
    rows = connection.execute(
        "SELECT a.asset_id,a.byte_size,d.job_id FROM product_avatar_assets a "
        "LEFT JOIN product_data_deletion_avatars d USING(asset_id)"
    )
    for identifier, size, covered_by_deletion in rows:
        filename = f"{UUID(identifier)}.webp"
        copied = _copy_file(original / filename, staged / filename, optional=covered_by_deletion is not None)
        if copied is not None and copied.st_size != size:
            raise RecoveryError("头像与登记的文件大小不一致")


def _copy_content(connection: sqlite3.Connection, original: Path, staged: Path) -> None:
    for (digest,) in connection.execute("SELECT DISTINCT digest FROM content_asset_ids"):
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise RecoveryError("内容媒体标识无效")
        _copy_file(original / digest, staged / digest)


def copy_media(
    source: sqlite3.Connection, destination: sqlite3.Connection, original: ProductSettings, staged: ProductSettings
) -> None:
    if source is destination or not destination.in_transaction:
        raise RecoveryError("复制快照媒体需要独立的目标数据库写事务")
    original_root = original.database_path.absolute().parent
    staged_root = staged.database_path.absolute().parent
    identities = _copy_recordings(source, recording_root(original), recording_root(staged))
    _copy_avatars(source, original_root / "avatars", staged_root / "avatars")
    _copy_content(source, content_root(original), content_root(staged))
    _copy_adaptations(source, adaptation_root(original), adaptation_root(staged))
    _copy_file(original_root / "local-invitation-key", staged_root / "local-invitation-key", optional=True)
    _rewrite_recording_identities(destination, identities)
