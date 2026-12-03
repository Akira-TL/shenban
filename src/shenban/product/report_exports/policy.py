import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import ConfigDict, Field, PositiveInt, field_validator

from shenban.product.contents.models import Positive
from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError
from shenban.product.report_authority.models import ApprovalModel, Reference, Validity
from shenban.product.report_authority.policy import load_approval_document


class PDFLayoutApproval(ApprovalModel):
    model_config = ConfigDict(validate_by_name=False)

    layout_id: Literal["rehabilitation-support-v1"]
    layout_approval_ref: Reference = Field(description="版式批准依据的标识")
    font_path: Path = Field(description="部署提供的字体绝对路径")

    @field_validator("font_path")
    @classmethod
    def absolute_font_path(cls, path: Path) -> Path:
        if not path.is_absolute() or "\x00" in str(path):
            raise ValueError("字体路径须为有效的绝对路径")
        return path


class OrganizationExportApproval(Validity):
    model_config = ConfigDict(validate_by_name=False)

    org_id: Reference
    policy_ref: Reference = Field(description="导出留存批准依据的标识")
    policy_revision: Positive
    purpose: Literal["rehabilitation_support_record"]
    ttl_seconds: PositiveInt
    pdf: PDFLayoutApproval | None


class ReportExportApprovals(ApprovalModel):
    approvals: tuple[OrganizationExportApproval, ...]

    @field_validator("approvals")
    @classmethod
    def unique_organizations(
        cls, approvals: tuple[OrganizationExportApproval, ...]
    ) -> tuple[OrganizationExportApproval, ...]:
        if len({approval.org_id for approval in approvals}) != len(approvals):
            raise ValueError("同一机构只能配置一份当前导出审批")
        return approvals


def _load_export_approvals(path: Path | None) -> ReportExportApprovals:
    if path is None:
        raise ValueError("未设置 SHENBAN_REPORT_EXPORT_POLICIES_PATH")
    return load_approval_document(path, ReportExportApprovals)


def _unavailable() -> ProductError:
    return ProductError(503, "EXPORT_POLICY_UNAVAILABLE", "报告导出审批配置不可用，请联系管理员")


class ReportExportPolicy:
    def __init__(self, settings: ProductSettings) -> None:
        self.settings = settings

    def require(self, org_id: UUID, now: datetime) -> OrganizationExportApproval:
        if now.utcoffset() is None:
            raise _unavailable()
        try:
            document = _load_export_approvals(self.settings.report_export_policies_path)
        except (OSError, ValueError):
            raise _unavailable() from None
        for approval in document.approvals:
            if approval.org_id == org_id and approval.valid_at(now):
                return approval
        raise _unavailable()


def main() -> int:
    parser = argparse.ArgumentParser(description="检查机构报告导出的外部审批材料")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("schema", help="输出审批材料字段定义")
    validate = commands.add_parser("validate", help="检查审批材料结构及文件权限")
    validate.add_argument("file", type=Path, nargs="?", help="默认使用 SHENBAN_REPORT_EXPORT_POLICIES_PATH")
    args = parser.parse_args()
    if args.command == "schema":
        print(json.dumps(ReportExportApprovals.model_json_schema(), ensure_ascii=False, indent=2))
        return 0

    path = args.file or ProductSettings.from_environment().report_export_policies_path
    try:
        _load_export_approvals(path)
    except (OSError, ValueError):
        print("报告导出审批材料无效，请检查文件路径、权限及字段", file=sys.stderr)
        return 1
    print("报告导出审批材料结构及文件权限校验通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
