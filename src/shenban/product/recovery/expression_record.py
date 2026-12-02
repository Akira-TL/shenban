from datetime import datetime
from sqlite3 import Connection
from uuid import uuid4

from shenban.product.audit_schema import AuditDiff
from shenban.product.database import ProductSettings, connect
from shenban.product.deletion_requests.disposal import erase_sessions
from shenban.product.deletion_requests.schema import prepare_expression_erasure
from shenban.product.expression_exports.repository import invalidate_record_exports
from shenban.product.recovery.events import ExpressionRecordErasure
from shenban.product.recovery.ledger import RecoveryError
from shenban.product.recovery.targets import require_scope


def restore_draft(connection: Connection, entry: ExpressionRecordErasure, actor: str, operation: str) -> None:
    job, session = str(entry.job_id), str(entry.session_id)
    if connection.execute("SELECT 1 FROM product_expression_records WHERE session_id=?", (session,)).fetchone():
        raise RecoveryError("旧表达会话已绑定其他确认记录")
    connection.execute(
        "INSERT INTO product_expression_recovery_sessions (session_id,actor_id,operation_id,job_id,"
        "removal_actor_id,removal_operation_id,command_json,applied) VALUES (?,?,?,?,?,?,?,0)",
        (session, actor, operation, job, str(entry.owner.actor_id), str(entry.operation_id), entry.model_dump_json()),
    )
    removed = erase_sessions(
        connection, "SELECT session_id FROM product_expression_recovery_sessions WHERE job_id=? AND applied=0", job
    )
    if removed != 1:
        raise RecoveryError("未能实际清除旧表达会话")
    connection.execute("UPDATE product_expression_recovery_sessions SET applied=1 WHERE job_id=?", (job,))


def restore_record(settings: ProductSettings, entry: ExpressionRecordErasure, now: datetime) -> None:
    job, child, actor = str(entry.job_id), str(entry.child_id), str(entry.owner.actor_id)
    record_id, session_id = str(entry.record_id), str(entry.session_id)
    with connect(settings) as connection:
        connection.execute("PRAGMA secure_delete=ON")
        prepare_expression_erasure(connection)
        if not require_scope(connection, entry.child_id, entry.owner.family_id):
            return
        existing = connection.execute(
            "SELECT job_id,child_id,session_id,actor_id,operation_id,request_digest "
            "FROM product_expression_record_deletions WHERE record_id=?",
            (record_id,),
        ).fetchone()
        if existing is not None:
            if existing != (job, child, session_id, actor, str(entry.operation_id), entry.request_digest):
                raise RecoveryError("旧副本中的单条表达删除与清单不一致")
            return
        session = connection.execute(
            "SELECT child_id,family_id,service_consent_id,actor_id,operation_id "
            "FROM product_expression_sessions WHERE session_id=?",
            (session_id,),
        ).fetchone()
        record = connection.execute(
            "SELECT child_id,session_id FROM product_expression_records WHERE record_id=?",
            (record_id,),
        ).fetchone()
        if session is None and record is None:
            return
        if session is None or session[:3] != (child, str(entry.owner.family_id), str(entry.consent_id)):
            raise RecoveryError("旧副本中的表达会话归属与清单不一致")
        if record is None:
            restore_draft(connection, entry, session[3], session[4])
            return
        if record != (child, session_id):
            raise RecoveryError("旧副本中的表达记录归属与清单不一致")

        exports = invalidate_record_exports(connection, entry.child_id, entry.record_id, now)
        connection.execute(
            "INSERT INTO product_expression_record_deletions (job_id,record_id,session_id,child_id,actor_id,"
            "operation_id,request_digest,relationship_id,relationship_revision,consent_id,consent_revision,"
            "expected_revision,reason,invalidated_exports,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'',?,?)",
            (
                job,
                record_id,
                session_id,
                child,
                actor,
                str(entry.operation_id),
                entry.request_digest,
                str(entry.owner.relationship_id),
                entry.owner.relationship_revision,
                str(entry.consent_id),
                entry.consent_revision,
                entry.expected_revision,
                exports,
                entry.created_at.timestamp(),
            ),
        )
        diff = AuditDiff(fields=("status", "deletionJobId", "invalidatedExports"), revision=entry.expected_revision + 1)
        connection.execute(
            "INSERT INTO product_audit_events (audit_id,actor_id,child_id,resource_type,resource_id,action,diff,"
            "purpose,request_id,server_time,result) VALUES (?,?,?,'expression_record',?,"
            "'expression_record.erasure_replayed',?,'service',?,?,'success')",
            (str(uuid4()), actor, child, record_id, diff.model_dump_json(by_alias=True), str(uuid4()), now.timestamp()),
        )
