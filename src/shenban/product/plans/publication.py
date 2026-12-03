import json
import sqlite3
from datetime import UTC, date, datetime, time
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from pydantic import Field

from shenban.product.audit_schema import AuditDiff
from shenban.product.children.age import age_in_timezone
from shenban.product.errors import FieldError, ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest
from shenban.product.notifications import stage_plan_delivery
from shenban.product.plans.content import resolve_tasks
from shenban.product.plans.models import PlanVersion, PublicationReceipt, PublishPlan, PublishPreview, TaskInput
from shenban.product.plans.permissions import PlanAccess
from shenban.product.plans.publication_policy import (
    PublicationApproval,
    publication_approval,
    publication_dates,
    verify_professional_boundary,
)
from shenban.product.plans.publication_store import (
    insert_publication,
    next_version,
    operation_receipt,
    record_publication_approval,
)
from shenban.product.plans.service import Plans
from shenban.product.plans.store import insert_draft, plan_for_update, revision_conflict, stored_version
from shenban.product.training_tasks import schedule_plan, unstarted_plan_tasks


def invalid(field: str, message: str) -> ProductError:
    return ProductError(
        422, "VALIDATION_FAILED", message, (FieldError(field=field, code="INVALID_FIELD", message=message),)
    )


class PolicyBoundPreview(PublishPreview):
    approval: PublicationApproval | None = Field(default=None, exclude=True, repr=False)

    @property
    def policy_binding(self) -> str | None:
        return secret_digest(self.approval.model_dump_json(by_alias=True)) if self.approval is not None else None


def require_draft(plan: PlanVersion) -> None:
    if plan.status != "draft":
        raise ProductError(409, "STATE_TRANSITION_INVALID", "当前计划没有可以发布的草稿")


def family_age(
    connection: sqlite3.Connection, draft: PlanVersion, start: date, end: date, zone: ZoneInfo
) -> tuple[int, int]:
    row = connection.execute(
        "SELECT birth_date,age_years FROM product_children WHERE child_id=?", (str(draft.child_id),)
    ).fetchone()
    if row is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "无法核对计划所属儿童")
    if row["birth_date"] is not None:
        birth = date.fromisoformat(row["birth_date"])
        low = age_in_timezone(birth, datetime.combine(start, time.min, zone), zone.key)
        high = age_in_timezone(birth, datetime.combine(end, time.min, zone), zone.key)
        return low, high
    age = row["age_years"]
    if age is None:
        raise invalid("childId", "发布前须核对儿童年龄与训练资源适用范围")
    return int(age), int(age)


class Publications:
    def __init__(self, plans: Plans) -> None:
        self.plans = plans

    def preview(
        self, session: ActiveSession, plan_id: UUID, org_id: str | None, effective_date: date | None
    ) -> PublishPreview:
        with self.plans.transaction() as connection:
            plan = stored_version(plan_for_update(connection, plan_id))
            access = self.plans.permissions.authorize(connection, session, plan.child_id, org_id, write=True)
            return self.calculate(connection, session, plan, access, effective_date, self.plans.clock())

    def calculate(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        draft: PlanVersion,
        access: PlanAccess,
        selected: date | None,
        now: datetime,
    ) -> PolicyBoundPreview:
        approval = publication_approval(draft, access, now)
        require_draft(draft)
        zone = ZoneInfo(access.timezone)
        if draft.timezone != zone.key:
            raise invalid("timezone", "草稿时区已变化，请先按当前家庭时区保存")
        today = now.astimezone(zone).date()
        effective, allowed_dates = publication_dates(approval, today, selected)
        instant = datetime.combine(effective, time.min, zone).astimezone(UTC)
        if instant.astimezone(zone).date() != effective:
            raise invalid("effectiveAt", "无法核对选定生效日的家庭时区起点")
        start = max(draft.start_date, effective)
        end = draft.end_date
        if not draft.tasks:
            raise invalid("tasks", "请至少添加一项训练任务后再发布")
        if start > end:
            raise invalid("effectiveAt", "所选生效区间内没有匹配星期的训练任务")
        if approval is not None:
            verify_professional_boundary(connection, draft, approval, effective)
        instructions = tuple(TaskInput.model_validate(task.model_dump()) for task in draft.tasks)
        checked = resolve_tasks(
            self.plans.catalog,
            connection,
            session,
            access.child.data_origin,
            instructions,
            draft.tasks,
            ages=family_age(connection, draft, start, end, zone),
        )
        eligible = draft.model_copy(update={"tasks": checked})
        if next(unstarted_plan_tasks(connection, eligible, effective), None) is None:
            raise invalid("effectiveAt", "该区间没有可新安排的任务，请调整生效日或任务")
        version = next_version(connection, draft.child_id)
        relevant = connection.execute(
            "SELECT task_instance_id,status,revision FROM product_training_task_instances "
            "WHERE child_id=? AND scheduled_date>=? AND status IN ('scheduled','in_progress','completed') "
            "ORDER BY task_instance_id",
            (access.child.child_id, effective.isoformat()),
        ).fetchall()
        approval_binding = (approval.model_dump_json(by_alias=True),) if approval is not None else ()
        preview_hash = secret_digest(
            json.dumps(
                (
                    session.session_id,
                    access.permit.model_dump_json(),
                    draft.model_dump_json(),
                    version,
                    instant.isoformat(),
                    today.isoformat(),
                    [tuple(row) for row in relevant],
                    *approval_binding,
                )
            )
        )
        return PolicyBoundPreview(
            plan_id=draft.plan_id,
            draft_version_id=draft.plan_version_id,
            child_id=draft.child_id,
            nickname=access.nickname,
            revision=draft.revision,
            next_version=version,
            timezone=zone.key,
            today=today,
            effective_date=effective,
            allowed_effective_dates=allowed_dates,
            effective_at=instant,
            coverage_start=start,
            coverage_end=end,
            weekly_minutes=sum(task.days * task.minutes_per_day for task in checked),
            tasks=checked,
            preview_hash=preview_hash,
            approval=approval,
        )

    def publish(
        self, session: ActiveSession, plan_id: UUID, org_id: str | None, body: PublishPlan, key: UUID, request_id: str
    ) -> PublicationReceipt:
        with self.plans.transaction(write=True) as connection:
            draft = stored_version(plan_for_update(connection, plan_id))
            access = self.plans.permissions.authorize(connection, session, draft.child_id, org_id, write=True)
            if (original := operation_receipt(connection, plan_id, access.permit, key, body)) is not None:
                return original
            require_draft(draft)
            if draft.revision != body.expected_revision:
                raise revision_conflict(draft.revision)
            effective = body.effective_at.astimezone(ZoneInfo(access.timezone)).date()
            now = self.plans.clock()
            preview = self.calculate(connection, session, draft, access, effective, now)
            if (body.effective_at, body.preview_hash) != (preview.effective_at, preview.preview_hash):
                raise ProductError(409, "PLAN_PREVIEW_CHANGED", "计划或排程已有变化，请重新核对发布预览")
            self.plans.permissions.recheck(connection, session, access)
            return self.commit(connection, draft, access, body, key, request_id, preview, now)

    def commit(
        self,
        connection: sqlite3.Connection,
        draft: PlanVersion,
        access: PlanAccess,
        body: PublishPlan,
        key: UUID,
        request_id: str,
        preview: PublishPreview,
        now: datetime,
    ) -> PublicationReceipt:
        commit_time = self.plans.clock()
        approval = publication_approval(draft, access, commit_time)
        preview_approval = preview.approval if isinstance(preview, PolicyBoundPreview) else None
        if approval != preview_approval or (
            approval is not None and preview.today != commit_time.astimezone(ZoneInfo(access.timezone)).date()
        ):
            raise ProductError(409, "PLAN_PREVIEW_CHANGED", "发布审批或家庭当地日期已变化，请重新核对预览")
        if approval is not None:
            verify_professional_boundary(connection, draft, approval, preview.effective_date)
        published = draft.model_copy(
            update={
                "plan_version_id": uuid4(),
                "version": preview.next_version,
                "status": "published",
                "tasks": preview.tasks,
            }
        )
        insert_draft(connection, published, published.model_dump_json(by_alias=True), now.timestamp())
        delivery = stage_plan_delivery(connection, published, preview.effective_date, now)
        task_count = schedule_plan(connection, published, preview.effective_date, delivery, now)
        result = PublicationReceipt(
            plan_version_id=published.plan_version_id,
            version=published.version,
            delivery_id=delivery,
            effective_at=preview.effective_at,
            scheduled_count=task_count,
        )
        insert_publication(
            connection,
            draft=draft,
            result=result,
            effective_on=preview.effective_date,
            permit=access.permit,
            key=key,
            body=body,
        )
        if approval is not None:
            record_publication_approval(
                connection, result.plan_version_id, approval.approval_ref, approval.policy_revision
            )
        consumed = draft.model_copy(update={"status": "superseded"})
        connection.execute(
            "UPDATE product_plan_versions SET status='superseded',snapshot_json=?,updated_at=? WHERE plan_version_id=?",
            (consumed.model_dump_json(by_alias=True), now.timestamp(), str(draft.plan_version_id)),
        )
        connection.execute(
            "INSERT INTO product_audit_events (audit_id,actor_id,org_id,child_id,resource_type,resource_id,"
            "action,diff,purpose,request_id,server_time,result) VALUES (?,?,?,?,'plan',?,'plan.published',?,'service',"
            "?,?,'success')",
            (
                str(uuid4()),
                access.permit.actor_id,
                access.permit.org_id,
                access.child.child_id,
                str(result.plan_version_id),
                AuditDiff(fields=("status", "planVersionId", "effectiveAt"), revision=draft.revision).model_dump_json(),
                request_id,
                now.timestamp(),
            ),
        )
        return result
