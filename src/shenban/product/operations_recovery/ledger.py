import fcntl
import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import UUID

from pydantic import model_validator

from shenban.product.database import ProductSettings, utc_now
from shenban.product.operations_recovery.config import (
    Approval,
    Configuration,
    OperationsError,
    OperationsModel,
    Sequence,
    private_directory,
    private_file,
)
from shenban.product.recovery.ledger import (
    attach,
    binding,
    matching_sequences,
    require_current,
    require_synthetic_store,
)


class LedgerPosition(OperationsModel):
    lineage: UUID
    sequence: Sequence
    last_event_id: UUID | None

    @model_validator(mode="after")
    def sequence_head(self) -> "LedgerPosition":
        if (self.sequence == 0) != (self.last_event_id is None):
            raise ValueError("删除清单序号与最后一条申请不匹配")
        return self


class RestoreCheckpoint(OperationsModel):
    approval: Approval
    position: LedgerPosition


@contextmanager
def lineage_lease(config: Configuration) -> Iterator[None]:
    path = private_file(config.locations.erasure_ledger)
    private_directory(path.parent)
    descriptor = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
    try:
        owned, visible = os.fstat(descriptor), path.lstat()
        if (owned.st_dev, owned.st_ino) != (visible.st_dev, visible.st_ino):
            raise OperationsError("删除清单文件已被替换")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise OperationsError("同一删除清单已有服务、备份或恢复作业") from None
        yield
        visible = path.lstat()
        if (owned.st_dev, owned.st_ino) != (visible.st_dev, visible.st_ino):
            raise OperationsError("操作期间删除清单文件已被替换")
    finally:
        os.close(descriptor)


def read_position(config: Configuration) -> LedgerPosition:
    path = private_file(config.locations.erasure_ledger)
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as conn:
        conn.execute("BEGIN")
        identity = conn.execute("SELECT lineage FROM erasure_identity WHERE id = 1").fetchone()
        counts = conn.execute(
            "SELECT COALESCE(MIN(seq),0), COALESCE(MAX(seq),0), COUNT(*) FROM erasure_events"
        ).fetchone()
        if identity is None or counts is None or (counts[2] != counts[1] or (counts[2] and counts[0] != 1)):
            raise OperationsError("删除清单标识不存在或序号有缺口")
        head = conn.execute("SELECT event_id FROM erasure_events WHERE seq = ?", (counts[1],)).fetchone()
        value = LedgerPosition(
            lineage=UUID(identity[0]), sequence=counts[1], last_event_id=UUID(head[0]) if head else None
        )
    if value.lineage != config.erasure_lineage or value.sequence < config.minimum_erasure_sequence:
        raise OperationsError("删除清单沿革不符，或低于批准的最低序号")
    return value


def require_checkpoint(config: Configuration, checkpoint: RestoreCheckpoint) -> LedgerPosition:
    checkpoint.approval.require_current(utc_now())
    position = read_position(config)
    if position != checkpoint.position:
        raise OperationsError("当前删除清单与独立批准的恢复检查点不一致")
    return position


def check_store(settings: ProductSettings, *, recovered: bool) -> LedgerPosition:
    path = private_file(settings.database_path)
    private_directory(path.parent)
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as conn:
        attach(conn, settings)
        conn.execute("BEGIN")
        require_synthetic_store(conn)
        applied, latest = matching_sequences(conn)
        stored = binding(conn)
        if stored is None:
            raise OperationsError("资料库缺少删除清单绑定")
        if recovered:
            require_current(conn)
        else:
            marker = conn.execute(
                "SELECT 1 FROM main.sqlite_master WHERE type='table' AND name='product_erasure_restore'"
            ).fetchone()
            if marker is None or applied > latest:
                raise OperationsError("待恢复资料库缺少有效隔离标记")
        if conn.execute("PRAGMA main.quick_check").fetchall() != [("ok",)]:
            raise OperationsError("SQLite 资料库完整性无法核验")
        if conn.execute("PRAGMA main.foreign_key_check").fetchone() is not None:
            raise OperationsError("资料库仍有无法核对的外键关系")
        row = conn.execute("SELECT event_id FROM erasure.erasure_events WHERE seq = ?", (applied,)).fetchone()
    return LedgerPosition(lineage=UUID(stored[0]), sequence=applied, last_event_id=UUID(row[0]) if row else None)
