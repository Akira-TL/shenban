from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime

from shenban.product.expression_exports.models import ExportStatus, Purpose
from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.grants.access import GrantPermit
from shenban.product.reports.models import Digest, ReportContent
from shenban.product.scenes.models import Revision

ReportFormat = Literal["json", "pdf"]


class ReportSelection(FrozenModel):
    report_version_id: UUID


class CreateReportExport(FrozenModel):
    resource_type: Literal["report_versions"]
    child_id: UUID
    filters: ReportSelection
    format: ReportFormat
    purpose: Purpose


class ReportExportOptions(FrozenModel):
    child_id: UUID
    report_version_id: UUID
    formats: tuple[ReportFormat, ...]
    error_code: Literal["EXPORT_POLICY_UNAVAILABLE"] | None = None


class ReportExportRequest(FrozenModel):
    export_id: UUID
    requester_id: UUID
    child_id: UUID
    resource_type: Literal["report_versions"] = "report_versions"
    filter_snapshot: ReportSelection
    format: ReportFormat
    purpose: Purpose
    status: ExportStatus
    expires_at: AwareDatetime
    file_ref: UUID | None = None
    error_code: str | None = None
    revision: Revision


class ReportExportLayout(FrozenModel):
    layout_id: str
    font_path: Path


class ReportExportBinding(FrozenModel):
    reader: GrantPermit
    signed_hash: Digest
    policy_ref: UUID
    policy_revision: Revision
    layout_approval_ref: UUID | None = None
    pdf_layout: ReportExportLayout | None = None


class ExportedReport(ReportContent):
    status: Literal["signed"] = "signed"
    revision: Revision
    submitted_by: UUID
    reviewed_by: UUID
    reviewed_at: AwareDatetime
    signed_by: UUID
    signed_at: AwareDatetime
    snapshot_hash: Digest


class ReportExportFile(FrozenModel):
    version: Literal[1] = 1
    generated_at: AwareDatetime
    report: ExportedReport
