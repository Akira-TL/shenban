import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import UUID, uuid4

from shenban.product.access import ProductAccess
from shenban.product.assessment_scales.catalog import AssessmentScales
from shenban.product.assessment_scales.models import ScaleOption
from shenban.product.assessments import repository
from shenban.product.assessments.authority import AssessmentAuthority, AssessmentChild, TherapistScope
from shenban.product.assessments.models import (
    Assessment,
    AssessmentAction,
    AssessmentDetail,
    AssessmentStatus,
    CreateAssessment,
    TransitionAssessment,
    invalid,
)
from shenban.product.assessments.repository import AssessmentPage, ListScope, StoredAssessment
from shenban.product.assessments.schema import SCHEMA
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest
from shenban.product.recovery.ledger import RecoveryError, attach, binding, require_current

TRANSITIONS: Mapping[tuple[AssessmentStatus, AssessmentAction], AssessmentStatus] = {
    ("pending", "start"): "in_progress",
    ("in_progress", "pause"): "paused",
    ("paused", "resume"): "in_progress",
    ("pending", "cancel"): "cancelled",
    ("in_progress", "cancel"): "cancelled",
    ("paused", "cancel"): "cancelled",
}


@dataclass(frozen=True)
class AssessmentContext:
    therapist: TherapistScope
    child: AssessmentChild
    stored: StoredAssessment


def unavailable() -> ProductError:
    return ProductError(503, "SERVICE_UNAVAILABLE", "暂时无法核对评估任务，请稍后重试", retryable=True)


class Assessments:
    def __init__(self, access: ProductAccess) -> None:
        self.access = access
        self.authority = AssessmentAuthority(access)
        self.catalog = AssessmentScales(access.settings)
        with connect(access.settings) as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def transaction(self, write: bool = False) -> Iterator[sqlite3.Connection]:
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
        except (OSError, RecoveryError, sqlite3.Error, ValueError):
            raise unavailable() from None

    def scales(self, session: ActiveSession, org_id: UUID, child_id: UUID) -> tuple[ScaleOption, ...]:
        with self.transaction() as conn:
            therapist = self.authority.therapist(conn, session, org_id)
            child = self.authority.child(conn, therapist, child_id)
            return self.catalog.available(conn, origin=child.origin, age_years=child.age_years, now=therapist.now)

    def list(
        self,
        session: ActiveSession,
        org_id: UUID,
        child_id: UUID,
        status: AssessmentStatus | None,
        cursor: str | None,
        limit: int,
    ) -> AssessmentPage:
        with self.transaction() as conn:
            therapist = self.authority.therapist(conn, session, org_id)
            self.authority.child(conn, therapist, child_id)
            scope = ListScope(
                actor_id=UUID(therapist.identity.user_id), org_id=org_id, child_id=child_id, status=status
            )
            return repository.page(conn, scope, limit, cursor)

    def context(
        self,
        conn: sqlite3.Connection,
        session: ActiveSession,
        org_id: UUID,
        assessment_id: UUID,
    ) -> AssessmentContext:
        therapist = self.authority.therapist(conn, session, org_id)
        row = repository.find(conn, org_id, assessment_id)
        child = self.authority.child(conn, therapist, UUID(row["child_id"]), assessment_id)
        return AssessmentContext(therapist, child, repository.stored(row))

    def require_current_scale(self, conn: sqlite3.Connection, context: AssessmentContext) -> None:
        child = context.child
        stored = context.stored
        current = self.catalog.require(
            conn,
            stored.assessment.scale_version_id,
            assessment_type=stored.assessment.type,
            origin=child.origin,
            age_years=child.age_years,
            now=context.therapist.now,
        )
        if current != stored.snapshot:
            raise unavailable()

    def read(self, session: ActiveSession, org_id: UUID, assessment_id: UUID) -> AssessmentDetail:
        with self.transaction() as conn:
            context = self.context(conn, session, org_id, assessment_id)
            try:
                self.require_current_scale(conn, context)
            except ProductError as error:
                if error.status not in (404, 410):
                    raise
                snapshot = None
            else:
                snapshot = context.stored.snapshot
            return AssessmentDetail(
                assessment=context.stored.assessment,
                answers=repository.answers(conn, assessment_id),
                scale_snapshot=snapshot,
                scale_available=snapshot is not None,
            )

    def create(
        self,
        session: ActiveSession,
        org_id: UUID,
        body: CreateAssessment,
        operation: UUID,
        request_id: str,
    ) -> Assessment:
        with self.transaction(True) as conn:
            therapist = self.authority.therapist(conn, session, org_id)
            child = self.authority.child(conn, therapist, body.child_id)
            digest = secret_digest(f"create:{body.model_dump_json(by_alias=True)}")
            prior = repository.receipt(conn, therapist, body.child_id, operation, digest)
            if prior is not None:
                return prior
            scale = self.catalog.require(
                conn,
                body.scale_version_id,
                assessment_type=body.type,
                origin=child.origin,
                age_years=child.age_years,
                now=therapist.now,
            )
            task = Assessment(
                assessment_id=uuid4(),
                child_id=body.child_id,
                org_id=org_id,
                type=body.type,
                scale_version_id=scale.scale_version_id,
                scale_title=scale.title,
                scale_kind=scale.kind,
                reason=body.reason,
                status="pending",
                cursor=scale.questions[0].question_id,
                revision=1,
                created_by=UUID(therapist.identity.user_id),
                created_at=therapist.now,
                updated_at=therapist.now,
            )
            repository.insert(conn, task, scale)
            repository.remember(conn, therapist, task, operation, digest, "created", request_id)
            return task

    def transition(
        self,
        session: ActiveSession,
        org_id: UUID,
        assessment_id: UUID,
        body: TransitionAssessment,
        operation: UUID,
        request_id: str,
    ) -> Assessment:
        with self.transaction(True) as conn:
            context = self.context(conn, session, org_id, assessment_id)
            task, therapist = context.stored.assessment, context.therapist
            digest = secret_digest(f"transition:{assessment_id}:{body.model_dump_json(by_alias=True)}")
            prior = repository.receipt(conn, therapist, task.child_id, operation, digest)
            if prior is not None:
                return prior
            if task.revision != body.expected_revision:
                raise ProductError(
                    409, "REVISION_CONFLICT", "评估任务已改变，请核对当前进度", current_revision=task.revision
                )
            target = TRANSITIONS.get((task.status, body.action))
            if target is None:
                raise ProductError(
                    409, "STATE_TRANSITION_INVALID", "当前评估状态不允许此操作", current_revision=task.revision
                )
            if body.action == "cancel" and body.reason is None:
                raise invalid("reason", "取消评估须填写原因")
            if body.action in ("start", "resume"):
                self.require_current_scale(conn, context)
            updated = task.model_copy(
                update={
                    "status": target,
                    "revision": task.revision + 1,
                    "updated_at": therapist.now,
                    "cancel_reason": body.reason if body.action == "cancel" else None,
                }
            )
            repository.store_transition(conn, updated, body.expected_revision)
            repository.remember(conn, therapist, updated, operation, digest, target, request_id)
            return updated
