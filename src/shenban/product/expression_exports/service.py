import hashlib
import sqlite3
from uuid import UUID, uuid4

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.expression_exports.authority import binding, expired, require_binding
from shenban.product.expression_exports.models import CreateExport, ExportRequest
from shenban.product.expression_exports.policy import retention_deadline
from shenban.product.expression_exports.repository import SCHEMA, ExportJob, audit, expire, insert, lookup, replay
from shenban.product.expression_records.repository import effective
from shenban.product.expression_records.service import ExpressionRecords
from shenban.product.expression_sessions.repository import transaction
from shenban.product.identity.models import ActiveSession
from shenban.product.report_exports.keys import reject_other_export_key


class ExpressionExports:
    def __init__(self, access: ProductAccess, records: ExpressionRecords) -> None:
        self.access = access
        self.records = records
        with connect(access.settings) as connection:
            connection.executescript(SCHEMA)

    def create(self, session: ActiveSession, body: CreateExport, key: UUID, request_id: str) -> ExportRequest:
        digest = hashlib.sha256(body.model_dump_json().encode()).hexdigest()
        with transaction(self.access.settings, write=True) as connection:
            scope = self.records.scope(connection, session, str(body.child_id))
            reject_other_export_key(connection, "product_report_exports", scope.activity.actor_id, key)
            reject_other_export_key(connection, "product_organization_metric_exports", scope.activity.actor_id, key)
            reject_other_export_key(connection, "product_ops_log_exports", scope.activity.actor_id, key)
            now = self.access.clock()
            expires_at = retention_deadline(scope.activity.data_origin, now, scope.expires_at)
            if expires_at <= now:
                raise expired()
            existing = replay(connection, scope.activity.actor_id, key, digest)
            if existing is not None:
                require_binding(existing, scope, session.identity)
                deadline = retention_deadline(existing.binding.data_origin, existing.created_at, scope.expires_at)
                return expire(connection, existing, now, deadline)
            selection = effective(body.filters, scope)
            view = ExportRequest(
                export_id=uuid4(),
                requester_id=UUID(scope.activity.actor_id),
                child_id=body.child_id,
                resource_type=body.resource_type,
                filter_snapshot=body.filters,
                format=body.format,
                purpose=body.purpose,
                status="queued",
                expires_at=expires_at,
                revision=1,
            )
            job = ExportJob(
                view,
                binding(scope, session.identity),
                selection,
                scope.activity.timezone,
                session.session_id,
                request_id,
                now,
            )
            insert(connection, job, key, digest)
            return view

    def current(self, connection: sqlite3.Connection, session: ActiveSession, export_id: UUID) -> ExportRequest:
        job = lookup(connection, export_id, session.identity.user_id)
        if job is None:
            raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前账号可访问的导出申请。")
        scope = self.records.scope(connection, session, str(job.view.child_id))
        deadline = retention_deadline(job.binding.data_origin, job.created_at, scope.expires_at)
        require_binding(job, scope, session.identity)
        return expire(connection, job, self.access.clock(), deadline)

    def status(self, session: ActiveSession, export_id: UUID) -> ExportRequest:
        with transaction(self.access.settings, write=True) as connection:
            return self.current(connection, session, export_id)

    def download(self, session: ActiveSession, export_id: UUID, request_id: str) -> bytes:
        with transaction(self.access.settings, write=True) as connection:
            view = self.current(connection, session, export_id)
            if view.status == "completed":
                content = connection.execute(
                    "SELECT payload FROM product_expression_exports WHERE export_id=? AND file_ref=?",
                    (str(export_id), str(view.file_ref)),
                ).fetchone()
                if content is None or not isinstance(content[0], bytes):
                    raise ProductError(503, "SERVICE_UNAVAILABLE", "本次导出文件暂时无法读取。")
                now = self.access.clock()
                if now >= view.expires_at:
                    raise expired()
                audit(connection, view, now, request_id, "expression_export.downloaded", ("fileRef",))
                return content[0]
        if view.status == "expired":
            raise expired()
        raise ProductError(409, "STATE_TRANSITION_INVALID", "本次导出尚无可下载的文件。")
