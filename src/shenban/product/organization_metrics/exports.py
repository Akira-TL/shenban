import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from shenban.product.audit_schema import AuditDiff
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.expression_exports.authority import expired
from shenban.product.expression_exports.policy import retention_deadline
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest
from shenban.product.organization_groups.store import group
from shenban.product.organization_metrics.export_policy import OrganizationMetricsExportPolicy
from shenban.product.organization_metrics.exports_models import (
    CreateOrganizationExport,
    OrganizationExportFile,
    OrganizationExportFilters,
    OrganizationExportReceipt,
)
from shenban.product.organization_metrics.service import MetricsScope, OrganizationMetricsService
from shenban.product.report_exports.keys import reject_other_export_key

SCHEMA = """
CREATE TABLE IF NOT EXISTS product_organization_metric_exports (
    export_id TEXT PRIMARY KEY,
    requester_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    scope_digest TEXT NOT NULL,
    payload_digest TEXT NOT NULL,
    receipt TEXT NOT NULL,
    generated_at TEXT NOT NULL,
    retention_digest TEXT,
    UNIQUE(requester_id, operation_id)
);
"""


@dataclass(frozen=True)
class ExportBinding:
    receipt: OrganizationExportReceipt
    payload_digest: str
    generated_at: datetime
    binds_report_scope: bool
    retention_digest: str | None


def scope_digest(conn: sqlite3.Connection, scope: MetricsScope, *, include_capabilities: bool = False) -> str:
    group_state = group(conn, str(scope.org_id), scope.group_id) if scope.group_id is not None else None
    children = sorted((str(child.child_id), child.timezone, child.scopes) for child in scope.children)
    authority = (scope.member.membership_id, scope.member.revision, scope.zone.key, scope.origin)
    legacy = (authority, group_state.revision if group_state else None, children)
    if not include_capabilities:
        return secret_digest(json.dumps(legacy))
    return secret_digest(json.dumps((*legacy, sorted(str(child) for child in scope.report_children))))


def audit(
    conn: sqlite3.Connection,
    scope: MetricsScope,
    export_id: UUID,
    action: str,
    request_id: str,
    now: datetime,
) -> None:
    diff = AuditDiff(fields=("filterSnapshot",), revision=1).model_dump_json(by_alias=True)
    conn.execute(
        "INSERT INTO product_audit_events "
        "(audit_id, actor_id, org_id, child_id, resource_type, resource_id, action, diff, purpose, "
        "request_id, server_time, result) VALUES (?, ?, ?, NULL, 'organization_metrics_export', ?, ?, ?, "
        "'service', ?, ?, 'success')",
        (
            str(uuid4()),
            scope.member.user_id,
            str(scope.org_id),
            str(export_id),
            f"organization_metrics_export.{action}",
            diff,
            request_id,
            now.timestamp(),
        ),
    )


class OrganizationExports:
    def __init__(self, metrics: OrganizationMetricsService) -> None:
        self.metrics = metrics
        self.policy = OrganizationMetricsExportPolicy(metrics.access.settings)
        with connect(metrics.access.settings) as conn:
            conn.executescript(SCHEMA)
            conn.execute("BEGIN IMMEDIATE")
            columns = conn.execute("PRAGMA table_info(product_organization_metric_exports)")
            if not any(column[1] == "retention_digest" for column in columns):
                conn.execute("ALTER TABLE product_organization_metric_exports ADD COLUMN retention_digest TEXT")

    def retention(self, scope: MetricsScope, now: datetime) -> tuple[datetime, str | None]:
        if scope.origin == "synthetic":
            return retention_deadline(scope.origin, now), None
        approval = self.policy.require(scope.org_id, now)
        remaining = (approval.expires_at - now).total_seconds()
        end = now + timedelta(seconds=approval.ttl_seconds) if approval.ttl_seconds < remaining else approval.expires_at
        return end, secret_digest(approval.model_dump_json(by_alias=True))

    def require_retention(self, scope: MetricsScope, receipt_digest: str | None, now: datetime) -> None:
        if scope.origin == "real" and self.retention(scope, now)[1] != receipt_digest:
            raise ProductError(403, "GRANT_DENIED", "原汇总导出的留存审批已发生变化，请重新生成文件")

    def snapshot(
        self,
        conn: sqlite3.Connection,
        scope: MetricsScope,
        filters: OrganizationExportFilters,
        now: datetime,
        *,
        include_capabilities: bool = True,
    ) -> str:
        current = self.metrics.project(
            conn, scope, filters.start, filters.end, filters.granularity, now, include_capabilities=include_capabilities
        )
        start, end = filters.comparison_start, filters.comparison_end
        comparison = (
            self.metrics.project(
                conn, scope, start, end, filters.granularity, now, include_capabilities=include_capabilities
            )
            if start is not None and end is not None
            else None
        )
        return OrganizationExportFile(
            generated_at=now, filter_snapshot=filters, current=current, comparison=comparison
        ).model_dump_json(by_alias=True)

    @staticmethod
    def visible(receipt: OrganizationExportReceipt, now: datetime) -> OrganizationExportReceipt:
        if now >= receipt.expires_at:
            return receipt.model_copy(update={"status": "expired", "revision": 2})
        return receipt

    def create(
        self, session: ActiveSession, body: CreateOrganizationExport, org_id: UUID | None, key: UUID, request_id: str
    ) -> OrganizationExportReceipt:
        filters = body.filters
        if org_id is not None and org_id != filters.org_id:
            raise self.metrics.directory.grants.denied()
        with self.metrics.transaction(write=True) as conn:
            now = self.metrics.access.clock().astimezone(UTC)
            scope = self.metrics.scope(conn, session, filters.org_id, filters.group_id)
            requester = scope.member.user_id
            reject_other_export_key(conn, "product_expression_exports", requester, key)
            reject_other_export_key(conn, "product_report_exports", requester, key)
            reject_other_export_key(conn, "product_ops_log_exports", requester, key)
            request_digest = secret_digest(body.model_dump_json())
            scope_key = scope_digest(conn, scope, include_capabilities=True)
            prior = conn.execute(
                "SELECT request_digest, scope_digest, receipt, retention_digest "
                "FROM product_organization_metric_exports WHERE requester_id=? AND operation_id=?",
                (requester, str(key)),
            ).fetchone()
            if prior is not None:
                if prior[0] != request_digest:
                    raise ProductError(409, "IDEMPOTENCY_MISMATCH", "原操作编号已用于不同的导出请求")
                if prior[1] not in (scope_key, scope_digest(conn, scope)):
                    raise self.metrics.directory.grants.denied()
                receipt = self.visible(OrganizationExportReceipt.model_validate_json(prior[2]), now)
                if receipt.status != "expired":
                    self.require_retention(scope, prior[3], now)
                return receipt
            retention_end, retention_digest = self.retention(scope, now)
            expires_at = min(retention_end, scope.member.expires_at)
            if now >= expires_at:
                raise expired()
            receipt = OrganizationExportReceipt(export_id=uuid4(), filter_snapshot=filters, expires_at=expires_at)
            payload = self.snapshot(conn, scope, filters, now)
            completed_at = self.metrics.access.clock()
            if completed_at >= expires_at:
                raise expired()
            self.require_retention(scope, retention_digest, completed_at)
            conn.execute(
                "INSERT INTO product_organization_metric_exports "
                "(export_id, requester_id, operation_id, request_digest, scope_digest, payload_digest, "
                "receipt, generated_at, retention_digest) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    str(receipt.export_id),
                    requester,
                    str(key),
                    request_digest,
                    scope_key,
                    secret_digest(payload),
                    receipt.model_dump_json(),
                    now.isoformat(),
                    retention_digest,
                ),
            )
            audit(conn, scope, receipt.export_id, "created", request_id, now)
            return receipt

    def current(
        self, conn: sqlite3.Connection, session: ActiveSession, export_id: UUID, org_id: UUID | None
    ) -> tuple[ExportBinding, MetricsScope] | None:
        row = conn.execute(
            "SELECT receipt, scope_digest, payload_digest, generated_at, retention_digest "
            "FROM product_organization_metric_exports "
            "WHERE export_id=? AND requester_id=?",
            (str(export_id), session.identity.user_id),
        ).fetchone()
        if row is None:
            return None
        receipt = OrganizationExportReceipt.model_validate_json(row[0])
        filters = receipt.filter_snapshot
        if org_id != filters.org_id:
            raise self.metrics.directory.grants.denied()
        scope = self.metrics.scope(conn, session, filters.org_id, filters.group_id)
        binds_report_scope = scope_digest(conn, scope, include_capabilities=True) == row[1]
        if not binds_report_scope and scope_digest(conn, scope) != row[1]:
            raise self.metrics.directory.grants.denied()
        return ExportBinding(receipt, row[2], datetime.fromisoformat(row[3]), binds_report_scope, row[4]), scope

    def status(self, session: ActiveSession, export_id: UUID, org_id: UUID | None) -> OrganizationExportReceipt | None:
        with self.metrics.transaction() as conn:
            current = self.current(conn, session, export_id, org_id)
            if current is None:
                return None
            binding, scope = current
            now = self.metrics.access.clock()
            receipt = self.visible(binding.receipt, now)
            if receipt.status != "expired":
                self.require_retention(scope, binding.retention_digest, now)
            return receipt

    def download(self, session: ActiveSession, export_id: UUID, org_id: UUID | None, request_id: str) -> bytes | None:
        with self.metrics.transaction(write=True) as conn:
            current = self.current(conn, session, export_id, org_id)
            if current is None:
                return None
            binding, scope = current
            now = self.metrics.access.clock()
            if self.visible(binding.receipt, now).status == "expired":
                raise expired()
            self.require_retention(scope, binding.retention_digest, now)
            payload = self.snapshot(
                conn,
                scope,
                binding.receipt.filter_snapshot,
                binding.generated_at,
                include_capabilities=binding.binds_report_scope,
            )
            if secret_digest(payload) != binding.payload_digest:
                raise ProductError(409, "REVISION_CONFLICT", "统计资料已经变化，请重新确认范围并生成文件")
            now = self.metrics.access.clock()
            if now >= binding.receipt.expires_at:
                raise expired()
            self.require_retention(scope, binding.retention_digest, now)
            audit(conn, scope, export_id, "downloaded", request_id, now)
            return payload.encode()
