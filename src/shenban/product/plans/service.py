import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from shenban.product.access import ProductAccess
from shenban.product.audit_schema import SCHEMA as AUDIT_SCHEMA
from shenban.product.contents.catalog import ContentCatalog
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.plan_withdrawals.schema import SCHEMA as WITHDRAWAL_SCHEMA
from shenban.product.plans.content import resolve_tasks
from shenban.product.plans.models import CreateDraft, PlanContext, PlanStatus, PlanVersion, ReplaceDraft
from shenban.product.plans.paging import PlanFilter, read_page
from shenban.product.plans.permissions import PlanPermissions
from shenban.product.plans.publication_store import PUBLICATION_SCHEMA
from shenban.product.plans.schema import SCHEMA
from shenban.product.plans.store import (
    DraftOperation,
    derived_version,
    insert_draft,
    plan_for_update,
    receipt,
    replace_draft,
    revision_conflict,
    save_receipt,
    stored_version,
)

CREATED_FIELDS = ("goal", "startDate", "endDate", "timezone", "tasks", "source", "authorId", "derivedFrom", "status")


class Plans:
    def __init__(self, access: ProductAccess) -> None:
        self.settings, self.clock = access.settings, access.clock
        self.permissions = PlanPermissions(access)
        self.catalog = ContentCatalog(self.settings, self.clock)
        with connect(self.settings) as conn:
            conn.executescript(AUDIT_SCHEMA + SCHEMA + PUBLICATION_SCHEMA + WITHDRAWAL_SCHEMA)

    @contextmanager
    def transaction(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        try:
            with connect(self.settings) as conn:
                conn.row_factory = sqlite3.Row
                conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield conn
        except (sqlite3.Error, OSError, ValueError, ZoneInfoNotFoundError):
            raise ProductError(503, "SERVICE_UNAVAILABLE", "训练计划暂时无法核对，请稍后重试", retryable=True) from None

    def list(
        self,
        session: ActiveSession,
        child_id: UUID,
        org_id: str | None,
        *,
        status: PlanStatus | None,
        cursor: str | None,
        limit: int,
    ) -> tuple[tuple[PlanVersion, ...], PlanContext, str | None]:
        with self.transaction() as conn:
            access = self.permissions.authorize(conn, session, child_id, org_id)
            today = self.clock().astimezone(ZoneInfo(access.timezone)).date()
            selection = PlanFilter(
                actor_id=access.permit.actor_id, child_id=child_id, org_id=org_id, status=status, as_of=today
            )
            plans, following = read_page(conn, selection, cursor, limit)
            context = PlanContext(
                child_id=child_id,
                nickname=access.nickname,
                timezone=access.timezone,
                today=today,
                can_edit=access.editor is not None,
                source=access.editor,
            )
            return plans, context, following

    def create(
        self,
        session: ActiveSession,
        child_id: UUID,
        org_id: str | None,
        body: CreateDraft,
        key: UUID,
        request_id: str,
    ) -> PlanVersion:
        with self.transaction(write=True) as conn:
            access = self.permissions.authorize(conn, session, child_id, org_id, write=True)
            assert access.editor is not None
            operation = DraftOperation(access.permit, "create", key, child_id, request_id, body)
            if (original := receipt(conn, operation)) is not None:
                return original
            current = conn.execute(
                "SELECT revision FROM product_plan_versions WHERE child_id=? AND status='draft'", (str(child_id),)
            ).fetchone()
            if current is not None:
                raise ProductError(
                    409, "STATE_TRANSITION_INVALID", "该儿童已有训练计划草稿，请重新读取", current_revision=current[0]
                )
            previous = derived_version(conn, child_id, body.derived_from).tasks if body.derived_from is not None else ()
            tasks = resolve_tasks(self.catalog, conn, session, access.child.data_origin, body.tasks, previous)
            result = PlanVersion(
                plan_id=uuid4(),
                plan_version_id=uuid4(),
                child_id=child_id,
                version=0,
                revision=1,
                source=access.editor,
                author_id=UUID(access.permit.actor_id),
                derived_from=body.derived_from,
                goal=body.goal,
                start_date=body.start_date,
                end_date=body.end_date,
                timezone=body.timezone,
                tasks=tasks,
                status="draft",
                weekly_minutes=sum(task.days * task.minutes_per_day for task in tasks),
            )
            self.permissions.recheck(conn, session, access)
            now = self.clock().timestamp()
            snapshot = result.model_dump_json(by_alias=True)
            insert_draft(conn, result, snapshot, now)
            save_receipt(conn, operation, result, snapshot, CREATED_FIELDS, now)
            return result

    def replace(
        self,
        session: ActiveSession,
        plan_id: UUID,
        org_id: str | None,
        body: ReplaceDraft,
        key: UUID,
        request_id: str,
    ) -> PlanVersion:
        with self.transaction(write=True) as conn:
            row = plan_for_update(conn, plan_id)
            child_id = UUID(row["child_id"])
            access = self.permissions.authorize(conn, session, child_id, org_id, write=True)
            assert access.editor is not None
            operation = DraftOperation(access.permit, "replace", key, plan_id, request_id, body)
            if (original := receipt(conn, operation)) is not None:
                return original
            current = stored_version(row)
            if current.status != "draft":
                raise ProductError(409, "STATE_TRANSITION_INVALID", "该计划没有可修改的草稿")
            if current.revision != body.expected_revision:
                raise revision_conflict(current.revision)
            tasks = resolve_tasks(self.catalog, conn, session, access.child.data_origin, body.tasks, current.tasks)
            result = current.model_copy(
                update={
                    "revision": current.revision + 1,
                    "source": access.editor,
                    "author_id": UUID(access.permit.actor_id),
                    "goal": body.goal,
                    "start_date": body.start_date,
                    "end_date": body.end_date,
                    "timezone": body.timezone,
                    "tasks": tasks,
                    "weekly_minutes": sum(task.days * task.minutes_per_day for task in tasks),
                }
            )
            fields = tuple(
                name
                for name, before, after in (
                    ("goal", current.goal, result.goal),
                    ("startDate", current.start_date, result.start_date),
                    ("endDate", current.end_date, result.end_date),
                    ("timezone", current.timezone, result.timezone),
                    ("tasks", current.tasks, result.tasks),
                    ("authorId", current.author_id, result.author_id),
                    ("source", current.source, result.source),
                )
                if before != after
            )
            self.permissions.recheck(conn, session, access)
            now = self.clock().timestamp()
            snapshot = result.model_dump_json(by_alias=True)
            replace_draft(conn, current, result, snapshot, now)
            save_receipt(conn, operation, result, snapshot, fields, now)
            return result
