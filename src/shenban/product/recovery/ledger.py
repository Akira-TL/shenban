import os
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID, uuid4

from shenban.product.database import ProductSettings, connect
from shenban.product.errors import ProductError
from shenban.product.recovery.events import ConsentWithdrawal, ErasureEntry, capture, capture_record, capture_recording

ROLLBACK_JOURNALS = frozenset(("delete", "truncate", "persist"))


class RecoveryError(RuntimeError):
    pass


def binding(connection: sqlite3.Connection) -> tuple[str, int] | None:
    exists = connection.execute(
        "SELECT 1 FROM main.sqlite_master WHERE type='table' AND name='product_erasure_binding'"
    ).fetchone()
    if not exists:
        return None
    row = connection.execute("SELECT lineage,applied_sequence FROM main.product_erasure_binding WHERE id=1").fetchone()
    if row is None:
        raise RecoveryError("资料库缺少恢复绑定")
    return str(row[0]), int(row[1])


def require_separate_file(path: Path, database: Path, *, create: bool) -> None:
    try:
        details = path.lstat()
    except FileNotFoundError:
        if not create:
            raise RecoveryError("需提供原有的删除清单") from None
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
        details = path.lstat()
    if (
        not stat.S_ISREG(details.st_mode)
        or stat.S_IMODE(details.st_mode) != 0o600
        or details.st_nlink != 1
        or details.st_uid != os.geteuid()
        or path.samefile(database)
    ):
        raise RecoveryError("删除清单必须为独立的私有文件")


def attach(connection: sqlite3.Connection, settings: ProductSettings, *, create: bool = False) -> None:
    path = settings.erasure_ledger_path
    if path is None:
        raise RecoveryError("需配置独立的删除清单")
    require_separate_file(path, settings.database_path, create=create)
    connection.execute("ATTACH DATABASE ? AS erasure", (str(path.absolute()),))
    for schema in ("main", "erasure"):
        mode = connection.execute(f"PRAGMA {schema}.journal_mode").fetchone()[0]
        if mode not in ROLLBACK_JOURNALS:
            raise RecoveryError("资料库与删除清单均需使用 SQLite 回滚日志")
        connection.execute(f"PRAGMA {schema}.synchronous=EXTRA")


def ledger_state(connection: sqlite3.Connection) -> tuple[str, int]:
    row = connection.execute(
        "SELECT lineage,(SELECT COALESCE(MAX(seq),0) FROM erasure.erasure_events) "
        "FROM erasure.erasure_identity WHERE id=1"
    ).fetchone()
    if row is None:
        raise RecoveryError("删除清单缺少恢复绑定")
    return str(row[0]), int(row[1])


def matching_sequences(connection: sqlite3.Connection) -> tuple[int, int]:
    product = binding(connection)
    lineage, latest = ledger_state(connection)
    if product is None or product[0] != lineage or product[1] > latest:
        raise RecoveryError("资料库与删除清单不匹配")
    return product[1], latest


def require_current(connection: sqlite3.Connection) -> None:
    applied, latest = matching_sequences(connection)
    if applied < latest:
        raise RecoveryError("资料库来自旧备份，需先重放删除清单")
    if connection.execute(
        "SELECT 1 FROM main.sqlite_master WHERE type='table' AND name='product_erasure_restore'"
    ).fetchone():
        raise RecoveryError("恢复副本中的删除清单重放还未完成")


def stage_restore(connection: sqlite3.Connection) -> None:
    connection.execute("CREATE TABLE IF NOT EXISTS main.product_erasure_restore (active INTEGER NOT NULL)")


def require_synthetic_store(connection: sqlite3.Connection) -> None:
    sources = connection.execute(
        "SELECT t.name FROM main.sqlite_master t,pragma_table_info(t.name,'main') c "
        "WHERE t.type='table' AND c.name='data_origin'"
    ).fetchall()
    for (name,) in sources:
        table = name.replace('"', '""')
        if connection.execute(f'SELECT 1 FROM main."{table}" WHERE data_origin=? LIMIT 1', ("real",)).fetchone():
            raise RecoveryError("本机工具只处理合成资料")
    real_identity = connection.execute(
        "SELECT 1 FROM main.identity_users WHERE identity_provider<>'local_research' LIMIT 1"
    ).fetchone()
    content = connection.execute("SELECT type FROM main.sqlite_master WHERE name='content_versions'").fetchone()
    if real_identity is not None or (
        content is not None
        and (
            content[0] != "table"
            or connection.execute("SELECT 1 FROM main.content_versions WHERE origin='real' LIMIT 1").fetchone()
        )
    ):
        raise RecoveryError("本机工具只处理合成资料")


def acknowledge(connection: sqlite3.Connection, sequence: int) -> None:
    updated = connection.execute(
        "UPDATE main.product_erasure_binding SET applied_sequence=? WHERE id=1 AND applied_sequence=?",
        (sequence, sequence - 1),
    )
    if updated.rowcount != 1:
        raise RecoveryError("删除清单的顺序无法核对")


def remember(connection: sqlite3.Connection, job_id: str, export_ids: tuple[UUID, ...] = ()) -> None:
    if binding(connection) is not None:
        append(connection, capture(connection, job_id, export_ids))


def remember_record(connection: sqlite3.Connection, job_id: UUID) -> None:
    if binding(connection) is not None:
        append(connection, capture_record(connection, str(job_id)))


def remember_recording(connection: sqlite3.Connection, job_id: str) -> None:
    if binding(connection) is not None:
        append(connection, capture_recording(connection, job_id))


def remember_consent_withdrawal(connection: sqlite3.Connection, event: ConsentWithdrawal) -> None:
    if binding(connection) is not None:
        append(connection, event)


def remember_voice_disabled(connection: sqlite3.Connection, voice_id: UUID, revision: int) -> None:
    from shenban.product.personal_voice.consent_recovery import capture_disabled_voice

    if binding(connection) is None:
        return
    row = connection.execute(
        "SELECT a.audit_id FROM product_audit_events a JOIN product_voice_profiles p ON p.voice_id=a.resource_id "
        "AND p.child_id=a.child_id WHERE p.voice_id=? AND p.enabled=0 AND p.revision=? "
        "AND a.resource_type='voice_profile' AND a.action='voice.disabled' AND a.result='success' "
        "AND json_extract(a.diff,'$.revision')=p.revision LIMIT 2",
        (str(voice_id), revision),
    ).fetchall()
    if len(row) != 1:
        raise RecoveryError("缺少与当前版本匹配的声线停用事实")
    audit_id = row[0][0]
    recorded = connection.execute("SELECT 1 FROM erasure.erasure_events WHERE event_id=?", (audit_id,)).fetchone()
    if recorded is None:
        append(connection, capture_disabled_voice(connection, audit_id))


def backfill_withdrawals(connection: sqlite3.Connection) -> None:
    from shenban.product.consents.recovery import capture_withdrawal
    from shenban.product.grants.recovery import backfill_restrictions, backfill_revocations
    from shenban.product.personal_voice.consent_recovery import (
        capture_disabled_voice,
        seal_withdrawn_consent,
        voice_store_exists,
    )

    if (
        connection.execute(
            "SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name='product_consent_jobs'"
        ).fetchone()
        is not None
    ):
        jobs = connection.execute(
            "SELECT j.job_id FROM main.product_consent_jobs j JOIN main.product_consents p USING(consent_id) "
            "WHERE p.revoked_at IS NOT NULL AND NOT EXISTS ("
            "SELECT 1 FROM erasure.erasure_events e WHERE e.event_id=j.job_id) ORDER BY j.created_at,j.rowid"
        ).fetchall()
        for (job_id,) in jobs:
            event = capture_withdrawal(connection, job_id)
            seal_withdrawn_consent(connection, event)
            append(connection, event)
    if voice_store_exists(connection):
        audits = connection.execute(
            "SELECT a.audit_id FROM main.product_audit_events a JOIN main.product_voice_profiles p "
            "ON p.voice_id=a.resource_id AND p.child_id=a.child_id WHERE a.resource_type='voice_profile' "
            "AND a.action='voice.disabled' AND a.result='success' AND NOT EXISTS ("
            "SELECT 1 FROM erasure.erasure_events e WHERE e.event_id=a.audit_id) ORDER BY a.server_time,a.rowid"
        ).fetchall()
        for (audit_id,) in audits:
            append(connection, capture_disabled_voice(connection, audit_id))
    backfill_revocations(connection)
    backfill_restrictions(connection)


def append(connection: sqlite3.Connection, command: ErasureEntry) -> None:
    inserted = connection.execute(
        "INSERT INTO erasure.erasure_events (event_id,command_json) VALUES (?,?) RETURNING seq",
        (str(command.job_id), command.model_dump_json()),
    ).fetchone()
    acknowledge(connection, int(inserted[0]))


def initialize(settings: ProductSettings) -> None:
    with connect(settings) as connection:
        product = binding(connection)
        if settings.erasure_ledger_path is None:
            if product is not None:
                raise RecoveryError("需配置独立的删除清单")
            return
        attach(connection, settings, create=product is None)
        connection.execute("BEGIN IMMEDIATE")
        if binding(connection) is None:
            existing = connection.execute(
                "SELECT 1 FROM erasure.sqlite_master WHERE name NOT LIKE 'sqlite_%' LIMIT 1"
            ).fetchone()
            if existing is not None:
                raise RecoveryError("缺少与已有删除清单配套的资料库绑定")
            create_binding(connection)
            for (job_id,) in connection.execute("SELECT job_id FROM product_data_deletion_jobs ORDER BY rowid"):
                remember(connection, job_id)
        require_current(connection)
        for (job_id,) in connection.execute(
            "SELECT d.job_id FROM main.product_expression_record_deletions d "
            "WHERE NOT EXISTS (SELECT 1 FROM erasure.erasure_events e WHERE e.event_id=d.job_id) "
            "ORDER BY d.created_at,d.rowid"
        ):
            append(connection, capture_record(connection, job_id))
        for (job_id,) in connection.execute(
            "SELECT d.job_id FROM main.recording_deletion_jobs d "
            "WHERE NOT EXISTS (SELECT 1 FROM erasure.erasure_events e WHERE e.event_id=d.job_id) "
            "ORDER BY d.created_at,d.rowid"
        ):
            append(connection, capture_recording(connection, job_id))
        backfill_withdrawals(connection)


def create_binding(connection: sqlite3.Connection) -> None:
    connection.execute(
        "CREATE TABLE main.product_erasure_binding (id INTEGER PRIMARY KEY CHECK(id=1),"
        "lineage TEXT NOT NULL,applied_sequence INTEGER NOT NULL CHECK(applied_sequence>=0))"
    )
    connection.execute(
        "CREATE TABLE erasure.erasure_identity (id INTEGER PRIMARY KEY CHECK(id=1),lineage TEXT NOT NULL)"
    )
    connection.execute(
        "CREATE TABLE erasure.erasure_events (seq INTEGER PRIMARY KEY AUTOINCREMENT,"
        "event_id TEXT NOT NULL UNIQUE,command_json TEXT NOT NULL)"
    )
    lineage = str(uuid4())
    connection.execute("INSERT INTO main.product_erasure_binding VALUES (1,?,0)", (lineage,))
    connection.execute("INSERT INTO erasure.erasure_identity VALUES (1,?)", (lineage,))


@contextmanager
def deletion_transaction(
    settings: ProductSettings, *, unavailable_message: str = "暂时无法保存删除申请，请稍后重试"
) -> Iterator[sqlite3.Connection]:
    try:
        with connect(settings) as connection:
            if settings.erasure_ledger_path is not None:
                attach(connection, settings)
            connection.execute("BEGIN IMMEDIATE")
            if settings.erasure_ledger_path is not None:
                require_current(connection)
            elif binding(connection) is not None:
                raise RecoveryError("需配置独立的删除清单")
            yield connection
    except (OSError, RecoveryError, sqlite3.Error, ValueError):
        raise ProductError(503, "SERVICE_UNAVAILABLE", unavailable_message, retryable=True) from None
