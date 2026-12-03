import sqlite3


def _invalidate_receipts(
    conn: sqlite3.Connection, predicate: str, references: tuple[str | int | None, ...], error: str
) -> None:
    if (
        conn.execute("SELECT 1 FROM main.sqlite_schema WHERE type='table' AND name='product_report_exports'").fetchone()
        is None
    ):
        return
    conn.execute(
        "UPDATE product_report_exports SET status='failed',error_code=?,revision=revision+1,"
        "file_ref=NULL,payload=NULL,lease_until=NULL WHERE status IN ('queued','running','completed') "
        f"AND {predicate}",
        (error, *references),
    )


def invalidate_grant(
    conn: sqlite3.Connection, child_id: str, grant_id: str, *, through_version: int | None = None
) -> None:
    _invalidate_receipts(
        conn,
        "child_id=? AND json_extract(binding_json,'$.reader.grant_id')=? "
        "AND (? IS NULL OR json_extract(binding_json,'$.reader.grant_version')<=?)",
        (child_id, grant_id, through_version, through_version),
        "GRANT_DENIED",
    )


def invalidate_consent(conn: sqlite3.Connection, child_id: str, consent_id: str) -> None:
    _invalidate_receipts(
        conn,
        "child_id=? AND EXISTS(SELECT 1 FROM json_each(binding_json,'$.reader.consent_bindings') "
        "WHERE json_extract(value,'$.consent_id')=?)",
        (child_id, consent_id),
        "CONSENT_REVOKED",
    )


def invalidate_member_reports(conn: sqlite3.Connection, org_id: str, membership_id: str, user_id: str) -> None:
    _invalidate_receipts(
        conn,
        "requester_id=? AND json_extract(binding_json,'$.reader.org_id')=? "
        "AND json_extract(binding_json,'$.reader.membership_id')=?",
        (user_id, org_id, membership_id),
        "GRANT_DENIED",
    )
