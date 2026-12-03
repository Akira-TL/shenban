import os
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from shenban.product.contents.models import Instant, Positive
from shenban.product.errors import FieldError, ProductError
from shenban.product.plans.models import PlanSource, PlanVersion
from shenban.product.plans.permissions import PlanAccess
from shenban.product.plans.store import stored_version
from shenban.product.report_authority.models import SYNTHETIC_PROVIDER, ApprovalModel, IdentityText, Reference, Validity
from shenban.product.report_authority.policy import load_approval_document

EffectiveDay = Literal["today", "next_day"]
PUBLISHED_VERSIONS = (
    "SELECT v.* FROM product_plan_versions v JOIN product_plan_publications p "
    "ON p.plan_version_id=v.plan_version_id AND p.child_id=v.child_id AND p.version=v.version "
    "WHERE v.child_id=? AND v.version>0 AND v.status<>'draft'"
)


class ReviewedDraftRevision(ApprovalModel):
    draft_version_id: Reference
    revision: Positive
    derived_from: Reference | None


class PublicationApproval(Validity):
    approval_ref: Reference
    policy_revision: Positive
    reviewed_by: Reference
    reviewed_at: Instant = Field(strict=False)
    review_status: Literal["approved"]
    child_id: Reference
    org_id: Reference | None
    publisher_id: Reference
    publisher_identity_provider: IdentityText
    publisher_identity_subject: IdentityText
    sources: Annotated[tuple[PlanSource, ...], Field(min_length=1, max_length=3)]
    effective_days: Annotated[tuple[EffectiveDay, ...], Field(min_length=1, max_length=2)]
    default_effective_day: EffectiveDay
    reviewed_professional_drafts: tuple[ReviewedDraftRevision, ...]

    @model_validator(mode="after")
    def consistent_review(self) -> Self:
        drafts = {(item.draft_version_id, item.revision) for item in self.reviewed_professional_drafts}
        if self.reviewed_by == self.publisher_id or self.reviewed_at > self.valid_from:
            raise ValueError("发布批准须在生效前由发布人以外的人员完成")
        if self.publisher_identity_provider in (SYNTHETIC_PROVIDER, "child_workspace"):
            raise ValueError("正式发布审批须绑定正式身份供应方")
        if (
            len(set(self.sources)) != len(self.sources)
            or len(set(self.effective_days)) != len(self.effective_days)
            or self.default_effective_day not in self.effective_days
            or len(drafts) != len(self.reviewed_professional_drafts)
        ):
            raise ValueError("发布来源、生效日和专业计划审核须明确且无重复")
        return self


class PublicationApprovals(ApprovalModel):
    approvals: tuple[PublicationApproval, ...]

    @model_validator(mode="after")
    def unique_scopes(self) -> Self:
        scopes = {(item.child_id, item.org_id, item.publisher_id) for item in self.approvals}
        if len(scopes) != len(self.approvals):
            raise ValueError("同一儿童、机构和发布人只能配置一份当前发布批准")
        return self


def unavailable() -> ProductError:
    return ProductError(503, "SERVICE_UNAVAILABLE", "当前没有启用或获准的训练计划发布条件")


def publication_approval(draft: PlanVersion, access: PlanAccess, now: datetime) -> PublicationApproval | None:
    child, permit = access.child, access.permit
    if (
        str(draft.child_id) != child.child_id
        or permit.child_id != child.child_id
        or permit.data_origin != child.data_origin
        or permit.scope != "plan.write"
        or permit.purpose != "service"
    ):
        raise ProductError(403, "GRANT_DENIED", "当前权限不足以发布该儿童训练计划")
    if child.data_origin == "synthetic":
        if os.environ.get("SHENBAN_SYNTHETIC_PLAN_PUBLISH") != "1":
            raise unavailable()
        return None

    path = Path(os.environ.get("SHENBAN_PLAN_PUBLICATION_APPROVALS_PATH", ""))
    if not path.is_absolute() or now.utcoffset() is None:
        raise unavailable()
    try:
        approvals = load_approval_document(path, PublicationApprovals)
    except (OSError, ValueError):
        raise unavailable() from None
    for approval in approvals.approvals:
        org_id = str(approval.org_id) if approval.org_id is not None else None
        if (
            approval.child_id == draft.child_id
            and org_id == permit.org_id
            and str(approval.publisher_id) == permit.actor_id
            and approval.publisher_identity_provider == permit.identity_provider
            and approval.publisher_identity_subject == permit.identity_subject
            and draft.source in approval.sources
            and approval.valid_at(now)
        ):
            return approval
    raise unavailable()


def publication_dates(
    approval: PublicationApproval | None, today: date, selected: date | None
) -> tuple[date, tuple[date, ...]]:
    tomorrow = today + timedelta(days=1)
    allowed: tuple[date, ...]
    if approval is None:
        allowed = (today, tomorrow)
        default = tomorrow
    else:
        allowed = tuple(
            day for key, day in (("today", today), ("next_day", tomorrow)) if key in approval.effective_days
        )
        default = today if approval.default_effective_day == "today" else tomorrow
    chosen = selected if selected is not None else default
    if chosen not in allowed:
        message = "请选择家庭当地的今天或下一日生效" if approval is None else "请选择当前发布审批允许的生效日"
        raise ProductError(
            422, "VALIDATION_FAILED", message, (FieldError(field="effectiveAt", code="INVALID_FIELD", message=message),)
        )
    return chosen, allowed


def lineage(conn: sqlite3.Connection, draft: PlanVersion) -> tuple[PlanVersion, ...]:
    parent_id = draft.derived_from
    upper = draft.version if draft.version > 0 else None
    parents: list[PlanVersion] = []
    while parent_id is not None:
        row = conn.execute(
            PUBLISHED_VERSIONS + " AND v.plan_version_id=?", (str(draft.child_id), str(parent_id))
        ).fetchone()
        if row is None:
            raise ProductError(409, "PLAN_PREVIEW_CHANGED", "无法核对计划引用的原发布版本")
        parent = stored_version(row)
        if upper is not None and parent.version >= upper:
            raise ProductError(409, "PLAN_PREVIEW_CHANGED", "计划派生的发布版本次序不一致")
        parents.append(parent)
        upper, parent_id = parent.version, parent.derived_from
    return tuple(parents)


def has_professional_source(conn: sqlite3.Connection, plan: PlanVersion) -> bool:
    if plan.source != "guardian":
        return True
    return (
        conn.execute(
            "SELECT 1 FROM product_plan_draft_history WHERE plan_version_id=COALESCE("
            "(SELECT draft_version_id FROM product_plan_publications WHERE plan_version_id=?),?) AND revision<=? "
            "AND json_extract(snapshot_json,'$.source') IN ('therapist','batch') LIMIT 1",
            (str(plan.plan_version_id), str(plan.plan_version_id), plan.revision),
        ).fetchone()
        is not None
    )


def verify_professional_boundary(
    conn: sqlite3.Connection, draft: PlanVersion, approval: PublicationApproval, effective: date
) -> None:
    parents = lineage(conn, draft)
    if approval.org_id is not None:
        return
    inherited = {parent.plan_version_id for parent in parents}
    rows = conn.execute(
        PUBLISHED_VERSIONS + " AND EXISTS(SELECT 1 FROM product_training_task_instances t "
        "WHERE t.plan_version_id=v.plan_version_id AND t.child_id=v.child_id "
        "AND t.status='scheduled' AND t.scheduled_date>=?)",
        (str(draft.child_id), effective.isoformat()),
    )
    for row in rows:
        prior = stored_version(row)
        if prior.plan_version_id not in inherited and any(
            has_professional_source(conn, item) for item in (prior, *lineage(conn, prior))
        ):
            raise ProductError(409, "PLAN_PREVIEW_CHANGED", "家长替换专业计划的未来安排须引用其原发布版本")
    if not any(has_professional_source(conn, item) for item in (draft, *parents)):
        return
    if approval.reviewed_by == draft.author_id or not any(
        (item.draft_version_id, item.revision, item.derived_from)
        == (draft.plan_version_id, draft.revision, draft.derived_from)
        for item in approval.reviewed_professional_drafts
    ):
        raise ProductError(409, "PLAN_PREVIEW_CHANGED", "专业计划的该草稿修订尚未获得发布审核")
    history = conn.execute(
        "SELECT snapshot_json,occurred_at FROM product_plan_draft_history WHERE plan_version_id=? AND revision=?",
        (str(draft.plan_version_id), draft.revision),
    ).fetchone()
    if (
        history is None
        or history["occurred_at"] > approval.reviewed_at.timestamp()
        or PlanVersion.model_validate_json(history["snapshot_json"]) != draft
    ):
        raise ProductError(409, "PLAN_PREVIEW_CHANGED", "审核所引用的草稿修订与保存记录不一致")
