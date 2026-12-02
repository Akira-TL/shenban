import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from uuid import UUID

from pydantic import ValidationError

from shenban.product.collections.plans.models import (
    CollectionPlanApproval,
    CollectionPlanManifest,
    CollectionPlanVersion,
    PlanKind,
)
from shenban.product.collections.plans.schema import initialize
from shenban.product.collections.plans.sources import resolve_items
from shenban.product.contents.storage import object_root
from shenban.product.database import Clock, ProductSettings, connect
from shenban.product.errors import ProductError
from shenban.product.grants.models import DataOrigin
from shenban.product.identity.models import ActiveSession, IdentityView

PUBLICATIONS = (
    "SELECT p.*, w.version_id AS withdrawn FROM collection_plan_versions p "
    "LEFT JOIN collection_plan_withdrawals w USING(version_id) WHERE p.kind=? AND p.origin=?"
)


def _not_found() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "没有适用的已发布采集计划版本")


def _invalid_evidence() -> ProductError:
    return ProductError(503, "SERVICE_UNAVAILABLE", "采集计划版本与审核证据无法核验")


class CollectionPlanCatalog:
    def __init__(self, settings: ProductSettings, clock: Clock) -> None:
        self.settings = settings
        self.clock = clock
        self.root = object_root(settings)
        initialize(settings)

    def _visible(self, identity: IdentityView, origin: DataOrigin) -> bool:
        return origin == "real" or (
            self.settings.allow_synthetic_data and identity.identity_provider == "local_research"
        )

    @contextmanager
    def _reading(self, connection: sqlite3.Connection | None) -> Iterator[sqlite3.Connection]:
        scope = connect(self.settings) if connection is None else nullcontext(connection)
        try:
            with scope as database:
                if connection is None:
                    database.execute("BEGIN")
                original_factory = database.row_factory
                database.row_factory = sqlite3.Row
                try:
                    yield database
                finally:
                    database.row_factory = original_factory
        except (sqlite3.Error, OSError):
            raise ProductError(503, "SERVICE_UNAVAILABLE", "采集计划目录暂时无法读取", retryable=True) from None

    def _version(
        self, connection: sqlite3.Connection, row: sqlite3.Row, age_years: int, now: datetime
    ) -> CollectionPlanVersion:
        try:
            plan = CollectionPlanManifest.model_validate_json(row["manifest"])
            published_at = datetime.fromtimestamp(row["published_at"], UTC)
        except (ValueError, TypeError, OverflowError, OSError):
            raise _invalid_evidence() from None
        if (
            str(plan.collection_plan_version_id) != row["version_id"]
            or str(plan.collection_plan_id) != row["plan_id"]
            or plan.version != row["version"]
            or plan.kind != row["kind"]
            or plan.data_origin != row["origin"]
        ):
            raise _invalid_evidence()
        if not plan.age_range.min_years <= age_years <= plan.age_range.max_years:
            raise _not_found()
        if row["withdrawn"] is not None:
            raise ProductError(410, "RESOURCE_EXPIRED", "采集计划版本已下架")
        try:
            approval = CollectionPlanApproval.model_validate_json(row["approval_document"])
        except ValidationError:
            raise _invalid_evidence() from None
        if approval.plan != plan or not approval.reviewed_at <= published_at <= now:
            raise _invalid_evidence()
        if approval.expires_at is not None and approval.expires_at <= now:
            raise ProductError(410, "RESOURCE_EXPIRED", "采集计划审核已到期")
        items = resolve_items(connection, self.root, plan, now)
        return approval.published_version(items, published_at)

    def available(
        self,
        session: ActiveSession,
        kind: PlanKind,
        origin: DataOrigin,
        age_years: int,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> tuple[CollectionPlanVersion, ...]:
        if not self._visible(session.identity, origin):
            return ()
        plans: list[CollectionPlanVersion] = []
        with self._reading(connection) as database:
            now = self.clock()
            rows = database.execute(
                PUBLICATIONS + " AND NOT EXISTS (SELECT 1 FROM collection_plan_versions n "
                "WHERE n.plan_id=p.plan_id AND n.version>p.version) "
                "ORDER BY p.published_at DESC,p.version_id DESC",
                (kind, origin),
            )
            for row in rows:
                try:
                    plans.append(self._version(database, row, age_years, now))
                except ProductError:
                    continue
        return tuple(plans)

    def require(
        self,
        session: ActiveSession,
        plan_version_id: UUID,
        kind: PlanKind,
        origin: DataOrigin,
        age_years: int,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> CollectionPlanVersion:
        return self.require_for_identity(
            session.identity, plan_version_id, kind, origin, age_years, connection=connection
        )

    def require_for_identity(
        self,
        identity: IdentityView,
        plan_version_id: UUID,
        kind: PlanKind,
        origin: DataOrigin,
        age_years: int,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> CollectionPlanVersion:
        if not self._visible(identity, origin):
            raise _not_found()
        with self._reading(connection) as database:
            row = database.execute(
                PUBLICATIONS + " AND p.version_id=?", (kind, origin, str(plan_version_id))
            ).fetchone()
            if row is None:
                raise _not_found()
            return self._version(database, row, age_years, self.clock())
