import sqlite3
from datetime import datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime

from shenban.product.access import ProductAccess
from shenban.product.assessments.repository import count_pending
from shenban.product.children.staff import AuthorizedTrainingChild, StaffChildDirectory
from shenban.product.errors import ApiModel, ProductError
from shenban.product.identity.models import ActiveSession, Role
from shenban.product.organization_groups.store import organization_timezone
from shenban.product.organization_metrics.service import OrganizationMetricsService
from shenban.product.overview.access import OverviewAccess
from shenban.product.overview.metrics import scheduled_in_window
from shenban.product.overview.models import MetricPeriod
from shenban.product.recordings.access import RecordingMediaAccess
from shenban.product.sample_annotations.authority import SampleAuthority
from shenban.product.sample_annotations.sources import count_pending_reviews


class QueueCount(ApiModel):
    child_count: int
    pending_count: int


class TrainingCompletionCount(ApiModel):
    child_count: int
    completed: int
    scheduled: int
    period: MetricPeriod


class TherapistSummary(ApiModel):
    org_id: UUID
    child_id: UUID | None
    child_count: int
    assessments: QueueCount | None
    reviews: QueueCount | None
    training: TrainingCompletionCount | None
    as_of: AwareDatetime


def queue(values: list[int]) -> QueueCount | None:
    return QueueCount(child_count=len(values), pending_count=sum(values)) if values else None


def therapist_children(
    directory: StaffChildDirectory,
    conn: sqlite3.Connection,
    session: ActiveSession,
    org_id: UUID,
    child_id: UUID | None,
) -> tuple[AuthorizedTrainingChild, ...]:
    member, children = directory.authorized_children(conn, session, str(org_id), child_id=child_id)
    if member.role != Role.THERAPIST:
        raise ProductError(403, "GRANT_DENIED", "当前成员没有康复师工作台权限")
    if child_id is not None and not children:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "当前机构没有可读取的儿童档案")
    return children


class TherapistWorkspace:
    def __init__(self, access: ProductAccess, media: RecordingMediaAccess) -> None:
        self.access = access
        self.metrics = OrganizationMetricsService(access)
        self.assessments = media.assessment_authority
        self.samples = SampleAuthority(access, media)
        self.progress = OverviewAccess(access)

    def worklists(
        self,
        conn: sqlite3.Connection,
        session: ActiveSession,
        org_id: UUID,
        children: tuple[AuthorizedTrainingChild, ...],
        now: datetime,
    ) -> tuple[QueueCount | None, QueueCount | None]:
        eligible = tuple(child.child_id for child in children if "assessment.write" in child.scopes)
        if not eligible:
            return None, None
        therapist = self.assessments.therapist(conn, session, org_id)
        assessments: list[int] = []
        reviews: list[int] = []
        for child_id in eligible:
            try:
                self.assessments.child(conn, therapist, child_id)
            except ProductError as error:
                if error.status not in (403, 404, 409):
                    raise
            else:
                assessments.append(count_pending(conn, org_id, child_id))

            try:
                scoped = self.samples.scope(conn, session, str(org_id), child_id, child_id)
                samples = self.samples.catalog_scope(conn, scoped, child_id)
            except ProductError as error:
                if error.status not in (403, 404, 409):
                    raise
            else:
                reviews.append(count_pending_reviews(conn, samples, now))
        return queue(assessments), queue(reviews)

    def training(
        self,
        conn: sqlite3.Connection,
        session: ActiveSession,
        org_id: UUID,
        child_id: UUID | None,
        children: tuple[AuthorizedTrainingChild, ...],
        now: datetime,
        days: int,
    ) -> TrainingCompletionCount | None:
        visible: list[AuthorizedTrainingChild] = []
        for child in children:
            if "progress.read" not in child.scopes:
                continue
            try:
                self.progress.authorize(conn, session, str(child.child_id), str(org_id), now, include_plan=False)
            except ProductError as error:
                if error.status not in (403, 404):
                    raise
            else:
                visible.append(child)
        if not visible:
            return None
        timezone = visible[0].timezone if child_id is not None else organization_timezone(conn, str(org_id))
        zone = ZoneInfo(timezone)
        today = now.astimezone(zone).date()
        period = MetricPeriod(start=today - timedelta(days=days - 1), end=today, timezone=timezone)
        first = datetime.combine(period.start, time.min, zone)
        following = datetime.combine(today + timedelta(days=1), time.min, zone)
        counts = [
            scheduled_in_window(conn, str(child.child_id), first, following, ZoneInfo(child.timezone), now)
            for child in visible
        ]
        return TrainingCompletionCount(
            child_count=len(visible),
            completed=sum(completed for completed, _ in counts),
            scheduled=sum(scheduled for _, scheduled in counts),
            period=period,
        )

    def read(self, session: ActiveSession, org_id: UUID, child_id: UUID | None, days: int) -> TherapistSummary:
        with self.metrics.transaction() as conn:
            conn.row_factory = sqlite3.Row
            children = therapist_children(self.metrics.directory, conn, session, org_id, child_id)
            now = self.access.clock()
            assessments, reviews = self.worklists(conn, session, org_id, children, now)
            training = self.training(conn, session, org_id, child_id, children, now, days)
            self.access.identities.current_identity(conn, session, self.access.clock())
            return TherapistSummary(
                org_id=org_id,
                child_id=child_id,
                child_count=len(children),
                assessments=assessments,
                reviews=reviews,
                training=training,
                as_of=now,
            )
