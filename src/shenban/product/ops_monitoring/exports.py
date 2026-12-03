import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Request, Response
from pydantic import AwareDatetime, Field, StrictInt, StringConstraints

from shenban.product.access import ProductAccess
from shenban.product.audit_schema import AuditDiff
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest
from shenban.product.report_exports.keys import reject_other_export_key
from shenban.product.ops_models.access import (
    Operation,
    Organization,
    Principal,
    gateway,
    key_header,
    require,
    transaction,
    unavailable,
)
from shenban.product.ops_models.contracts import Environment, PositiveCount
from shenban.product.ops_monitoring import telemetry
from shenban.product.ops_monitoring.contracts import LogFilter, LogRow, LogsQuery, RequestScope
from shenban.product.organizations.access import organization_selection
from shenban.product.responses import ApiReply, response_meta

SCHEMA = """
CREATE TABLE IF NOT EXISTS product_ops_log_exports (
    export_id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    digest TEXT NOT NULL,
    policy_id TEXT NOT NULL,
    environment TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    row_count INTEGER NOT NULL CHECK(row_count>=0),
    purpose TEXT NOT NULL,
    payload_json TEXT,
    UNIQUE(org_id,owner_id,operation_id)
);
CREATE INDEX IF NOT EXISTS product_ops_log_exports_owner ON product_ops_log_exports(org_id,owner_id,created_at);
"""


class ExportLogs(FrozenModel):
    filters: LogFilter
    purpose: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class CreateLogExport(ExportLogs):
    resource_type: Literal["ops_logs"]
    format: Literal["json"]


class PolicyQuery(RequestScope):
    environment: Environment


class ExportPolicy(FrozenModel):
    query: PolicyQuery
    policy_id: UUID
    valid_until: AwareDatetime
    max_rows: Annotated[StrictInt, Field(ge=1, le=10_000)]
    retention_seconds: PositiveCount
    quota_window_seconds: PositiveCount
    max_exports: PositiveCount


class LogExport(FrozenModel):
    export_id: UUID
    status: Literal["completed", "expired"]
    expires_at: AwareDatetime
    row_count: int
    revision: Literal[1, 2] = 1


class ExportProjection(FrozenModel):
    filters: LogFilter
    rows: tuple[LogRow, ...]
    generated_at: AwareDatetime


def policy(principal: Principal, environment: str, now: datetime) -> ExportPolicy:
    transport = None if principal.research_session else gateway()
    if transport is None:
        raise unavailable()
    query = PolicyQuery(org_id=principal.org_id, actor_id=principal.actor_id, environment=environment)
    result = transport.post("telemetry/exportpolicy", query, ExportPolicy, verify=True)
    if result.query != query or result.valid_until <= now:
        raise unavailable()
    return result


class LogExports:
    def __init__(self, access: ProductAccess) -> None:
        self.access = access
        with connect(access.settings) as conn:
            conn.executescript(SCHEMA)

    def create(
        self,
        session: ActiveSession,
        org: str | None,
        body: ExportLogs,
        key: UUID,
        request_id: str,
    ) -> LogExport:
        digest = secret_digest(body.model_dump_json())
        with transaction(self.access.settings) as conn:
            actor = require(conn, self.access, session, org, "ops.logs.export", production=True)
            require(conn, self.access, session, str(actor.org_id), "ops.logs.read", production=True)
            self.check_other_exports(conn, actor, key)
            stored = self.previous(conn, actor, key, digest)
        rules = policy(actor, body.filters.environment, self.access.clock())
        if stored is not None:
            with transaction(self.access.settings) as conn:
                require(conn, self.access, session, str(actor.org_id), "ops.logs.export", production=True)
                require(conn, self.access, session, str(actor.org_id), "ops.logs.read", production=True)
            return stored
        query = LogsQuery(org_id=actor.org_id, actor_id=actor.actor_id, filters=body.filters, limit=rules.max_rows)
        result = telemetry.logs(actor, query)
        with transaction(self.access.settings, write=True) as conn:
            require(conn, self.access, session, str(actor.org_id), "ops.logs.export", production=True)
            require(conn, self.access, session, str(actor.org_id), "ops.logs.read", production=True)
            if result.next_cursor is not None:
                raise ProductError(422, "VALIDATION_FAILED", "日志超过获准导出数量，请缩短时间窗口或缩小筛选范围")
            self.check_other_exports(conn, actor, key)
            stored = self.previous(conn, actor, key, digest)
            if stored is not None:
                return stored
            now = self.access.clock()
            if rules.valid_until <= now:
                raise unavailable()
            conn.execute(
                "UPDATE product_ops_log_exports SET payload_json=NULL WHERE expires_at<=? AND payload_json IS NOT NULL",
                (now.timestamp(),),
            )
            used = conn.execute(
                "SELECT count(*) FROM product_ops_log_exports WHERE org_id=? AND owner_id=? AND created_at>=?",
                (str(actor.org_id), str(actor.actor_id), now.timestamp() - rules.quota_window_seconds),
            ).fetchone()[0]
            if used >= rules.max_exports:
                raise ProductError(
                    429,
                    "RATE_LIMITED",
                    "当前导出频率已达到获准上限",
                    retryable=True,
                    retry_after=rules.quota_window_seconds,
                )
            expires = min(rules.valid_until, now + timedelta(seconds=rules.retention_seconds))
            identifier = uuid4()
            payload = ExportProjection(filters=body.filters, rows=result.logs, generated_at=now).model_dump_json(
                by_alias=True
            )
            conn.execute(
                "INSERT INTO product_ops_log_exports VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    str(identifier),
                    str(actor.org_id),
                    str(actor.actor_id),
                    str(key),
                    digest,
                    str(rules.policy_id),
                    body.filters.environment,
                    now.timestamp(),
                    expires.timestamp(),
                    len(result.logs),
                    body.purpose,
                    payload,
                ),
            )
            self.audit(conn, actor, identifier, "ops_logs.exported", request_id, now)
            return LogExport(export_id=identifier, status="completed", expires_at=expires, row_count=len(result.logs))

    @staticmethod
    def check_other_exports(conn: sqlite3.Connection, actor: Principal, key: UUID) -> None:
        user = str(actor.actor_id)
        reject_other_export_key(conn, "product_expression_exports", user, key)
        reject_other_export_key(conn, "product_report_exports", user, key)
        reject_other_export_key(conn, "product_organization_metric_exports", user, key)

    def previous(self, conn: sqlite3.Connection, actor: Principal, key: UUID, digest: str) -> LogExport | None:
        row = conn.execute(
            "SELECT export_id,expires_at,row_count,digest FROM product_ops_log_exports "
            "WHERE org_id=? AND owner_id=? AND operation_id=?",
            (str(actor.org_id), str(actor.actor_id), str(key)),
        ).fetchone()
        if row is None:
            return None
        if row["digest"] != digest:
            raise ProductError(409, "IDEMPOTENCY_MISMATCH", "该操作编号已用于不同的日志导出")
        expires = datetime.fromtimestamp(row["expires_at"], UTC)
        return self.receipt(UUID(row["export_id"]), expires, row["row_count"])

    def receipt(self, identifier: UUID, expires: datetime, count: int) -> LogExport:
        expired = expires <= self.access.clock()
        return LogExport(
            export_id=identifier,
            expires_at=expires,
            row_count=count,
            status="expired" if expired else "completed",
            revision=2 if expired else 1,
        )

    def belongs(self, session: ActiveSession, identifier: UUID) -> bool:
        with transaction(self.access.settings) as conn:
            return (
                conn.execute(
                    "SELECT 1 FROM product_ops_log_exports WHERE export_id=? AND owner_id=?",
                    (str(identifier), session.identity.user_id),
                ).fetchone()
                is not None
            )

    def status(self, session: ActiveSession, org: str | None, identifier: UUID) -> LogExport | None:
        if not self.belongs(session, identifier):
            return None
        with transaction(self.access.settings) as conn:
            actor = require(conn, self.access, session, org, "ops.logs.export", production=True)
            require(conn, self.access, session, str(actor.org_id), "ops.logs.read", production=True)
            row = self.locate(conn, actor, identifier, allow_expired=True)
        expires = datetime.fromtimestamp(row["expires_at"], UTC)
        view = self.receipt(identifier, expires, row["row_count"])
        if view.status == "completed":
            rules = policy(actor, row["environment"], self.access.clock())
            with transaction(self.access.settings) as conn:
                require(conn, self.access, session, str(actor.org_id), "ops.logs.export", production=True)
                require(conn, self.access, session, str(actor.org_id), "ops.logs.read", production=True)
            if rules.policy_id != UUID(row["policy_id"]):
                raise ProductError(403, "GRANT_DENIED", "原导出授权已变更，请重新生成")
        return view

    def download(self, session: ActiveSession, org: str | None, identifier: UUID, request_id: str) -> str:
        with transaction(self.access.settings) as conn:
            actor = require(conn, self.access, session, org, "ops.logs.export", production=True)
            require(conn, self.access, session, str(actor.org_id), "ops.logs.read", production=True)
            row = self.locate(conn, actor, identifier)
        rules = policy(actor, row["environment"], self.access.clock())
        with transaction(self.access.settings, write=True) as conn:
            require(conn, self.access, session, str(actor.org_id), "ops.logs.export", production=True)
            require(conn, self.access, session, str(actor.org_id), "ops.logs.read", production=True)
            row = self.locate(conn, actor, identifier)
            if UUID(row["policy_id"]) != rules.policy_id or self.access.clock() >= rules.valid_until:
                raise ProductError(403, "GRANT_DENIED", "原导出授权已变更，请重新生成")
            payload = ExportProjection.model_validate_json(row["payload_json"])
            self.audit(conn, actor, identifier, "ops_logs.downloaded", request_id, self.access.clock())
            return payload.model_dump_json(by_alias=True)

    def locate(
        self, conn: sqlite3.Connection, actor: Principal, identifier: UUID, *, allow_expired: bool = False
    ) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM product_ops_log_exports WHERE export_id=? AND org_id=? AND owner_id=?",
            (str(identifier), str(actor.org_id), str(actor.actor_id)),
        ).fetchone()
        if row is None:
            raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前账号可下载的日志导出")
        if not allow_expired and (row["payload_json"] is None or row["expires_at"] <= self.access.clock().timestamp()):
            raise ProductError(410, "RESOURCE_EXPIRED", "日志导出已过期，请重新生成")
        return row

    @staticmethod
    def audit(
        conn: sqlite3.Connection, actor: Principal, identifier: UUID, action: str, request_id: str, now: datetime
    ) -> None:
        conn.execute(
            "INSERT INTO product_audit_events "
            "(audit_id,actor_id,org_id,resource_type,resource_id,action,diff,purpose,request_id,server_time,result) "
            "VALUES (?,?,?,'ops_log_export',?,?,?,'service',?,?,'success')",
            (
                str(uuid4()),
                str(actor.actor_id),
                str(actor.org_id),
                str(identifier),
                action,
                AuditDiff(fields=("filters",), revision=1).model_dump_json(),
                request_id,
                now.timestamp(),
            ),
        )


def mount_ops_log_exports(router: APIRouter, access: ProductAccess) -> LogExports:
    service = LogExports(access)

    @router.post("/ops/log-exports", status_code=201)
    def export(
        body: ExportLogs,
        request: Request,
        response: Response,
        idempotency_key: Operation,
        org_id: Organization = None,
    ) -> ApiReply[LogExport]:
        session = access.write(request)
        key_header(request)
        meta = response_meta(response, access.clock)
        result = service.create(
            session, organization_selection(request, org_id), body, idempotency_key, meta.request_id
        )
        return ApiReply(data=result, meta=meta)

    @router.get("/ops/log-exports/{export_id}/download")
    def download(export_id: UUID, request: Request, response: Response, org_id: Organization = None) -> Response:
        session = access.session(request)
        meta = response_meta(response, access.clock)
        payload = service.download(session, organization_selection(request, org_id), export_id, meta.request_id)
        return Response(
            payload,
            media_type="application/json",
            headers={
                "Cache-Control": "no-store",
                "X-Request-ID": meta.request_id,
                "X-Content-Type-Options": "nosniff",
                "Content-Disposition": 'attachment; filename="shenban-logs.json"',
            },
        )

    return service
