import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from uuid import UUID, uuid4
from zoneinfo import ZoneInfoNotFoundError

from shenban.product.access import ProductAccess
from shenban.product.audit_schema import AuditDiff
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest
from shenban.product.notifications.report_events import enqueue_report_event, report_event_id
from shenban.product.recovery.ledger import RecoveryError, attach, binding, require_current
from shenban.product.reports import repository, source
from shenban.product.reports.access import ReportAccess, ReportScope
from shenban.product.reports.models import (
    ReportFilters,
    ReportVersion,
    ReviewReport,
    SaveConclusion,
    SignReport,
    invalid_field,
)
from shenban.product.reports.paging import ListedReports, page
from shenban.product.reports.schema import SCHEMA
from shenban.product.reports.signing import ReportSigning
from shenban.product.reports.workflow import ReportWorkflow, state_error


def check_revision(report: ReportVersion, expected: int) -> None:
    if report.revision != expected:
        raise ProductError(
            409, "REVISION_CONFLICT", "报告已有更新，请重新核对当前修订", current_revision=report.revision
        )


def write_outcome(
    conn: sqlite3.Connection,
    scope: ReportScope,
    report: ReportVersion,
    key: UUID,
    digest: str,
    action: str,
    request_id: str,
    fields: tuple[str, ...],
) -> None:
    repository.remember(conn, scope, report, key, digest)
    conn.execute(
        "INSERT INTO product_audit_events (audit_id,actor_id,child_id,org_id,resource_type,resource_id,"
        "action,diff,purpose,request_id,server_time,result) VALUES (?,?,?,?,'report',?,?,?,'service',?,?,'success')",
        (
            str(uuid4()),
            scope.identity.user_id,
            str(report.child_id),
            str(report.org_id),
            str(report.report_version_id),
            f"report.{action}",
            AuditDiff(fields=fields, revision=report.revision).model_dump_json(),
            request_id,
            scope.now.timestamp(),
        ),
    )


class Reports:
    def __init__(self, access: ProductAccess) -> None:
        self.access = access
        self.permissions = ReportAccess(access)
        self.workflow = ReportWorkflow(access, self.permissions)
        self.signing = ReportSigning(self.workflow)
        with connect(access.settings) as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def transaction(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        try:
            settings = self.access.settings
            with connect(settings) as conn:
                conn.row_factory = sqlite3.Row
                if settings.erasure_ledger_path is not None:
                    attach(conn, settings)
                conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                if settings.erasure_ledger_path is not None:
                    require_current(conn)
                elif binding(conn) is not None:
                    raise RecoveryError("需配置独立的删除清单")
                yield conn
        except (OSError, sqlite3.Error, RecoveryError, ValueError, ZoneInfoNotFoundError):
            raise ProductError(503, "SERVICE_UNAVAILABLE", "暂时无法核对评估报告，请稍后重试", retryable=True) from None

    def list(
        self, session: ActiveSession, org_id: UUID | None, child_id: UUID, filters: ReportFilters
    ) -> ListedReports:
        filters.validate_period()
        with self.transaction() as conn:
            scope = self.permissions.read(conn, session, child_id, org_id)
            include_working = self.permissions.can_edit(conn, scope)
            return page(conn, scope, filters, include_working)

    def read_version(self, session: ActiveSession, org_id: UUID | None, version_id: UUID) -> ReportVersion:
        with self.transaction() as conn:
            return self.version_in(conn, session, org_id, version_id)

    def version_in(
        self,
        conn: sqlite3.Connection,
        session: ActiveSession,
        org_id: UUID | None,
        version_id: UUID,
        *,
        child_id: UUID | None = None,
    ) -> ReportVersion:
        record = repository.find(conn, version_id)
        if record is None:
            if org_id is None:
                raise source.missing()
            original = source.find(conn, version_id)
            if child_id is not None and original.child_id != child_id:
                raise source.missing()
            scope = self.permissions.read(conn, session, original.child_id, org_id, original.org_id, version_id)
            if not self.permissions.can_edit(conn, scope) or repository.latest(conn, original.report_id):
                raise source.missing()
            return self.current_view(scope, original.initial_version())
        report = record.view
        if child_id is not None and report.child_id != child_id:
            raise source.missing()
        scope = self.permissions.read(conn, session, report.child_id, org_id, report.org_id, version_id)
        if report.status != "signed" and not self.permissions.can_edit(conn, scope):
            raise source.missing()
        return report

    def writer(
        self, conn: sqlite3.Connection, session: ActiveSession, org_id: UUID | None, report_id: UUID
    ) -> tuple[ReportScope, source.ReportSource]:
        if org_id is None:
            raise self.permissions.grants.denied()
        original = source.find(conn, report_id)
        scope = self.permissions.read(conn, session, original.child_id, org_id, original.org_id, report_id)
        self.permissions.require_editor(conn, scope)
        return scope, original

    def draft(self, session: ActiveSession, org_id: UUID | None, report_id: UUID) -> ReportVersion:
        with self.transaction() as conn:
            scope, original = self.writer(conn, session, org_id, report_id)
            latest = repository.latest(conn, report_id)
            report = latest.view if latest is not None else original.initial_version()
            return self.current_view(scope, report)

    def current_view(self, scope: ReportScope, report: ReportVersion) -> ReportVersion:
        return report.model_copy(update={"actions": self.workflow.actions(scope, report)})

    def save(
        self,
        session: ActiveSession,
        org_id: UUID | None,
        report_id: UUID,
        body: SaveConclusion,
        key: UUID,
        request_id: str,
    ) -> ReportVersion:
        digest = secret_digest(f"report.edit:{report_id}:{body.model_dump_json(by_alias=True)}")
        with self.transaction(write=True) as conn:
            scope, original = self.writer(conn, session, org_id, report_id)
            if body.scores_ref is not None and body.scores_ref != original.assessment_id:
                raise invalid_field("scoresRef", "评分须来自本报告关联的评估完成凭据")
            previous = repository.previous(conn, scope, report_id, key, digest)
            latest = repository.latest(conn, report_id)
            report = latest.view if latest is not None else original.initial_version()
            if previous is not None:
                return self.current_view(scope, previous) if previous == report else previous
            check_revision(report, body.expected_revision)
            baseline = replace(original, timezone=report.period.tz).initial_version()
            if not source.matches_source(report, baseline):
                raise state_error(report, "报告分数和评估完成凭据无法一致核对")
            new_version = report.status == "signed"
            update_scores = report.scores != baseline.scores
            if (
                report.status not in ("signed", "returned")
                and body.conclusion == report.conclusion
                and (report.status != "draft" or not update_scores)
            ):
                repository.remember(conn, scope, report, key, digest)
                return self.current_view(scope, report)
            edited = report.model_copy(
                update={
                    "report_version_id": uuid4() if new_version else report.report_version_id,
                    "version": report.version + 1 if new_version else report.version,
                    "revision": report.revision + 1,
                    "status": "draft",
                    "conclusion": body.conclusion,
                    "scores": baseline.scores,
                    "author_id": UUID(scope.identity.user_id),
                    "updated_at": scope.now,
                    "submitted_by": None,
                    "reviewed_by": None,
                    "reviewed_at": None,
                    "return_reason": None,
                    "signed_by": None,
                    "signed_at": None,
                    "snapshot_hash": None,
                    "notification_event_id": None,
                }
            )
            if latest is None or new_version:
                repository.insert(conn, edited)
            else:
                repository.replace(conn, repository.VersionRecord(edited), body.expected_revision)
            fields = (
                ("conclusion", "status", "version", "scores") if update_scores else ("conclusion", "status", "version")
            )
            write_outcome(conn, scope, edited, key, digest, "edited", request_id, fields)
            return self.current_view(scope, edited)

    def review(
        self,
        session: ActiveSession,
        org_id: UUID | None,
        report_id: UUID,
        body: ReviewReport,
        key: UUID,
        request_id: str,
    ) -> ReportVersion:
        digest = secret_digest(f"report.review:{report_id}:{body.model_dump_json(by_alias=True)}")
        with self.transaction(write=True) as conn:
            scope, original = self.writer(conn, session, org_id, report_id)
            previous = repository.previous(conn, scope, report_id, key, digest)
            latest = repository.latest(conn, report_id)
            report = latest.view if latest is not None else original.initial_version()
            if previous is not None:
                return self.current_view(scope, previous) if previous == report else previous
            check_revision(report, body.expected_revision)
            if latest is None or report.version != body.version:
                raise state_error(report, "请先保存并选择当前待复核的报告版本")
            changed = self.workflow.review(conn, scope, original, report, body)
            repository.replace(conn, changed, body.expected_revision)
            write_outcome(conn, scope, changed.view, key, digest, body.action, request_id, ("status", "review"))
            return self.current_view(scope, changed.view)

    def sign(
        self,
        session: ActiveSession,
        org_id: UUID | None,
        report_id: UUID,
        body: SignReport,
        key: UUID,
        request_id: str,
    ) -> ReportVersion:
        digest = secret_digest(f"report.sign:{report_id}:{body.model_dump_json(by_alias=True)}")
        with self.transaction(write=True) as conn:
            scope, original = self.writer(conn, session, org_id, report_id)
            previous = repository.previous(conn, scope, report_id, key, digest)
            latest = repository.latest(conn, report_id)
            report = latest.view if latest is not None else original.initial_version()
            if previous is not None:
                return self.current_view(scope, previous) if previous == report else previous
            check_revision(report, body.expected_revision)
            if latest is None or body.version != report.version:
                raise state_error(report, "须选择当前已批准的报告版本")
            event_id = report_event_id(report.report_version_id)
            changed, scope = self.signing.sign(conn, session, scope, original, latest, body, event_id)
            repository.replace(conn, changed, body.expected_revision)
            recorded = enqueue_report_event(
                conn,
                child_id=report.child_id,
                report_version_id=report.report_version_id,
                version=report.version,
                request_id=request_id,
                now=scope.now,
            )
            if recorded != changed.view.notification_event_id:
                raise sqlite3.IntegrityError("签发快照和报告通知回执不一致")
            write_outcome(
                conn,
                scope,
                changed.view,
                key,
                digest,
                "signed",
                request_id,
                ("status", "signedBy", "signedAt", "snapshotHash", "notificationEventId"),
            )
            return self.current_view(scope, changed.view)
