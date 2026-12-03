import json
import os
import stat
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from uuid import UUID

from pydantic import BaseModel

from shenban.product.database import ProductSettings
from shenban.product.errors import ProductError
from shenban.product.identity.models import IdentityView
from shenban.product.report_authority.models import (
    SYNTHETIC_PROVIDER,
    OrganizationApproval,
    ReportAction,
    ReportApprovals,
)

MAX_APPROVALS_BYTES = 1024 * 1024


@dataclass(frozen=True)
class Qualification:
    policy_ref: UUID
    policy_revision: int
    qualification_ref: UUID
    approval: OrganizationApproval = field(repr=False, compare=False)


def _reject_duplicate_fields(pairs: list[tuple[str, object]]) -> None:
    if len({key for key, _ in pairs}) != len(pairs):
        raise ValueError("审批材料的 JSON 对象不能包含重复字段")


def load_approval_document[Document: BaseModel](
    path: Path, model: type[Document], *, max_bytes: int = MAX_APPROVALS_BYTES
) -> Document:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= max_bytes:
            raise ValueError("审批材料须为非空普通文件，且大小不超过已配置的上限")
        if info.st_uid not in (0, os.geteuid()):
            raise ValueError("审批文件须由服务账户或系统管理员持有")
        if info.st_mode & (stat.S_IWGRP | stat.S_IRWXO) or not info.st_mode & (stat.S_IRUSR | stat.S_IRGRP):
            raise ValueError("审批文件须允许所有者或所属组读取，禁止组写入及其他用户访问")
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            payload = stream.read(max_bytes + 1)
        if len(payload) != info.st_size or os.fstat(descriptor).st_ctime_ns != info.st_ctime_ns:
            raise ValueError("审批文件在读取过程中发生变化")
    finally:
        os.close(descriptor)
    try:
        json.loads(payload.decode("utf-8"), object_pairs_hook=_reject_duplicate_fields)
        return model.model_validate_json(payload)
    except (UnicodeError, RecursionError, OverflowError):
        raise ValueError("审批材料须使用 UTF-8 JSON 及可表示的带时区时间") from None


def load_approvals(path: Path | None) -> ReportApprovals:
    if path is None:
        raise ValueError("未设置 SHENBAN_REPORT_APPROVALS_PATH")
    return load_approval_document(path, ReportApprovals)


def _denied() -> ProductError:
    return ProductError(403, "GRANT_DENIED", "当前身份在此机构没有有效的报告操作资格")


class ReportAuthority:
    def __init__(self, settings: ProductSettings) -> None:
        self.settings = settings

    def _current_approval(self, org_id: UUID, now: datetime) -> OrganizationApproval:
        try:
            approvals = load_approvals(self.settings.report_approvals_path)
        except (OSError, ValueError):
            raise ProductError(503, "SERVICE_UNAVAILABLE", "报告资格配置不可用，请联系管理员") from None
        for approval in approvals.approvals:
            if approval.org_id == org_id and approval.valid_at(now):
                return approval
        raise _denied()

    def require(
        self,
        identity: IdentityView,
        org_id: UUID,
        action: ReportAction,
        now: datetime,
        *,
        approval: OrganizationApproval | None = None,
    ) -> Qualification:
        if (
            identity.status != "active"
            or identity.identity_provider in (SYNTHETIC_PROVIDER, "child_workspace")
            or now.utcoffset() is None
            or identity.verified_at is None
            or identity.verified_at.utcoffset() is None
            or identity.verified_at > now
        ):
            raise _denied()
        approval = approval if approval is not None else self._current_approval(org_id, now)
        if approval.org_id != org_id or not approval.valid_at(now):
            raise _denied()
        matching = tuple(
            entry
            for entry in approval.qualifications
            if str(entry.user_id) == identity.user_id
            and entry.identity_provider == identity.identity_provider
            and entry.identity_subject == identity.identity_subject
            and action in entry.actions
            and entry.valid_at(now)
        )
        if len(matching) != 1:
            raise _denied()
        return Qualification(approval.policy_ref, approval.policy_revision, matching[0].qualification_ref, approval)

    def available(self, identity: IdentityView, org_id: UUID, action: ReportAction, now: datetime) -> bool:
        try:
            self.require(identity, org_id, action, now)
        except ProductError:
            return False
        return True
