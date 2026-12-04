import sqlite3

from shenban.product.deletion_requests.models import DeletionResult
from shenban.product.devices.media.erasure import erase_session_playbacks
from shenban.product.errors import ProductError

SESSIONS = "SELECT session_id FROM product_data_deletion_expressions WHERE job_id=?"
RECORDS = "SELECT record_id FROM product_data_deletion_expressions WHERE job_id=? AND record_id IS NOT NULL"


def erase_expressions(connection: sqlite3.Connection, job_id: str, invalidated_exports: int) -> DeletionResult:
    for table in (
        "product_expression_record_operations",
        "product_expression_record_edits",
        "product_expression_record_deletions",
        "product_expression_confirm_operations",
        "product_expression_record_versions",
    ):
        connection.execute(f"DELETE FROM {table} WHERE record_id IN ({RECORDS})", (job_id,))
    removed_records = connection.execute(
        f"DELETE FROM product_expression_records WHERE record_id IN ({RECORDS})", (job_id,)
    ).rowcount
    removed_sessions = erase_sessions(connection, SESSIONS, job_id)
    expected, expected_records = connection.execute(
        "SELECT count(*),count(record_id) FROM product_data_deletion_expressions WHERE job_id=?", (job_id,)
    ).fetchone()
    if (removed_sessions, removed_records) != (expected, expected_records):
        raise ProductError(409, "DELETION_TARGET_CHANGED", "处置时资料清单与已核验的范围不同")
    return DeletionResult(
        expression_records=removed_records, expression_sessions=removed_sessions, expression_exports=invalidated_exports
    )


def erase_sessions(connection: sqlite3.Connection, sessions: str, job_id: str) -> int:
    erase_session_playbacks(connection, sessions, job_id)
    connection.execute(
        "DELETE FROM product_playback_events WHERE playback_id IN "
        f"(SELECT playback_id FROM product_playback_attempts WHERE session_id IN ({sessions}))",
        (job_id,),
    )
    for table in (
        "product_playback_attempts",
        "expression_recognition_cancellations",
        "expression_recognition_jobs",
        "product_expression_recording_sources",
        "product_expression_session_versions",
    ):
        connection.execute(f"DELETE FROM {table} WHERE session_id IN ({sessions})", (job_id,))
    return connection.execute(
        f"DELETE FROM product_expression_sessions WHERE session_id IN ({sessions})", (job_id,)
    ).rowcount
