import logging
import sqlite3
from dataclasses import replace
from threading import Event

from shenban.product.errors import ProductError
from shenban.product.report_exports import pdf, repository
from shenban.product.report_exports.models import ExportedReport, ReportExportFile
from shenban.product.report_exports.repository import ReportExportJob
from shenban.product.report_exports.service import ReportExports

LEASE_SECONDS = 60


def claim(service: ReportExports) -> ReportExportJob | None:
    with service.reports.transaction() as conn:
        if not repository.has_work(conn, service.access.clock()):
            return None
    with service.reports.transaction(write=True) as conn:
        now = service.access.clock()
        repository.expire_due(conn, now)
        job = repository.next_job(conn, now)
        if job is None:
            return None
        view = repository.transition(conn, job, "running", now, lease_until=now.timestamp() + LEASE_SECONDS)
        return replace(job, view=view)


def generate(service: ReportExports, job: ReportExportJob) -> bytes:
    with service.reports.transaction() as conn:
        target, policy, _ = service.authority.for_worker(conn, job, generate=True)
    if job.view.format == "pdf":
        if policy.pdf is None:
            raise ProductError(503, "EXPORT_POLICY_UNAVAILABLE", "报告 PDF 版式暂不可用。")
        return pdf.render_pdf(target.report, font_path=policy.pdf.font_path, generated_at=service.access.clock())
    selected = target.report.model_dump(include=set(ExportedReport.model_fields))
    result = ReportExportFile(generated_at=service.access.clock(), report=ExportedReport.model_validate(selected))
    return result.model_dump_json(by_alias=True).encode()


def running(conn: sqlite3.Connection, job: ReportExportJob) -> ReportExportJob | None:
    current = repository.lookup(conn, job.view.export_id)
    if current is not None and current.view.status == "running" and current.view.revision == job.view.revision:
        return current
    return None


def process(service: ReportExports, job: ReportExportJob) -> None:
    try:
        payload = generate(service, job)
        with service.reports.transaction(write=True) as conn:
            current = running(conn, job)
            if current is None:
                return
            target, _, end = service.authority.for_worker(conn, current)
            repository.transition(conn, current, "completed", target.scope.now, deadline=end, payload=payload)
        return
    except ProductError as failure:
        code = failure.code
    except (OSError, ValueError, RuntimeError):
        code = "EXPORT_GENERATION_FAILED"
    with service.reports.transaction(write=True) as conn:
        current = running(conn, job)
        if current is None:
            return
        now = service.access.clock()
        if now >= current.view.expires_at or code == "RESOURCE_EXPIRED":
            repository.expire(conn, current, now, now)
        else:
            repository.transition(conn, current, "failed", now, error_code=code)


def maintain(service: ReportExports, stop: Event, wake: Event) -> None:
    while not stop.is_set():
        wake.clear()
        try:
            while not stop.is_set() and (job := claim(service)) is not None:
                process(service, job)
        except (OSError, ProductError, ValueError):
            logging.getLogger(__name__).warning("报告导出队列暂不可用，将重试。")
        wake.wait(1)
