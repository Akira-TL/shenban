import sqlite3

from shenban.product.errors import ProductError

PLAYBACKS = "product_device_playbacks"
CAPTURES = "product_device_captures"
BINDINGS = "product_device_bindings"
PLAYBACK_DATA = ("product_device_playback_receipts", "product_device_playback_commands", PLAYBACKS)


def has_table(connection: sqlite3.Connection, table: str) -> bool:
    return (
        connection.execute("SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name=?", (table,)).fetchone()
        is not None
    )


def remove_capture_purge_trigger(connection: sqlite3.Connection) -> None:
    if (
        connection.execute(
            "SELECT 1 FROM main.sqlite_schema WHERE type='trigger' AND name='product_device_capture_purge'"
        ).fetchone()
        is not None
    ):
        connection.execute("DROP TRIGGER main.product_device_capture_purge")


def discard_child_captures(connection: sqlite3.Connection, child_id: str) -> None:
    remove_capture_purge_trigger(connection)
    if has_table(connection, CAPTURES):
        connection.execute(
            "UPDATE product_device_captures SET discarded=1,revision=revision+1,"
            "state=CASE WHEN state='reserved' AND start_at IS NULL THEN 'cancelled' ELSE state END,"
            "connection=CASE WHEN state='reserved' AND start_at IS NULL THEN 'unknown' ELSE connection END "
            "WHERE child_id=? AND discarded=0",
            (child_id,),
        )


def cancel_reserved_playbacks(connection: sqlite3.Connection, job_id: str) -> None:
    if has_table(connection, PLAYBACKS):
        connection.execute(
            "UPDATE product_device_playbacks SET active=0,delivery='cancelled' "
            "WHERE active=1 AND start_dispatched=0 AND playback_id IN ("
            "SELECT p.playback_id FROM product_playback_attempts p JOIN product_data_deletion_expressions e "
            "ON e.session_id=p.session_id AND e.actor_id=p.actor_id WHERE e.job_id=?)",
            (job_id,),
        )


def pending_captures(connection: sqlite3.Connection, child_id: str) -> int:
    if not has_table(connection, CAPTURES):
        return 0
    pending: int = connection.execute(
        "SELECT count(*) FROM product_device_captures WHERE child_id=? "
        "AND start_at IS NOT NULL AND state NOT IN ('stopped','rejected','cancelled')",
        (child_id,),
    ).fetchone()[0]
    return pending


def pending_playbacks(connection: sqlite3.Connection, job_id: str, child_id: str | None) -> int:
    if not has_table(connection, PLAYBACKS):
        return 0
    selected = (
        "EXISTS (SELECT 1 FROM product_playback_attempts p JOIN product_data_deletion_expressions e "
        "ON e.session_id=p.session_id AND e.actor_id=p.actor_id WHERE p.playback_id=d.playback_id AND e.job_id=?)"
    )
    params = (job_id,)
    if child_id is not None and has_table(connection, BINDINGS):
        selected += (
            " OR EXISTS (SELECT 1 FROM product_device_bindings b WHERE b.binding_id=d.binding_id AND b.child_id=?)"
        )
        params = (job_id, child_id)
    pending: int = connection.execute(
        "SELECT count(*) FROM product_device_playbacks d WHERE active=1 AND start_dispatched=1 AND (" + selected + ")",
        params,
    ).fetchone()[0]
    return pending


def _erase_playback_data(connection: sqlite3.Connection, selection: str, identifier: str) -> None:
    if not has_table(connection, PLAYBACKS):
        return
    if (
        connection.execute(
            f"SELECT 1 FROM product_device_playbacks WHERE playback_id IN ({selection}) "
            "AND active=1 AND start_dispatched=1 LIMIT 1",
            (identifier,),
        ).fetchone()
        is not None
    ):
        raise ProductError(409, "DEVICE_RECEIPT_UNCONFIRMED", "外设播报仍待核对停止回执")
    for table in PLAYBACK_DATA:
        if has_table(connection, table):
            connection.execute(f"DELETE FROM {table} WHERE playback_id IN ({selection})", (identifier,))


def erase_session_playbacks(connection: sqlite3.Connection, sessions: str, job_id: str) -> None:
    _erase_playback_data(
        connection, f"SELECT playback_id FROM product_playback_attempts WHERE session_id IN ({sessions})", job_id
    )


def erase_child_media(connection: sqlite3.Connection, child_id: str) -> None:
    if pending_captures(connection, child_id):
        raise ProductError(409, "DEVICE_RECEIPT_UNCONFIRMED", "外设录音仍待核对停止回执")
    if has_table(connection, CAPTURES):
        connection.execute("DELETE FROM product_device_captures WHERE child_id=?", (child_id,))
    if has_table(connection, BINDINGS):
        _erase_playback_data(
            connection,
            "SELECT p.playback_id FROM product_device_playbacks p JOIN product_device_bindings b USING(binding_id) "
            "WHERE b.child_id=?",
            child_id,
        )
