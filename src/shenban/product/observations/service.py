import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from shenban.product.access import ProductAccess
from shenban.product.child_workspace.access import guardian_authority
from shenban.product.database import connect
from shenban.product.deletion_requests.whole_child import require_open
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession, IdentityView
from shenban.product.identity.store import secret_digest
from shenban.product.observations.models import (
    FamilyObservation,
    ObservationEdit,
    ObservationFilter,
    ObservationInput,
    ObservationPeriod,
    invalid_field,
)
from shenban.product.observations.repository import ObservationScope, find, operation_receipt, page, save_receipt
from shenban.product.observations.schema import SCHEMA
from shenban.product.recovery.ledger import RecoveryError, attach, binding, require_current


@dataclass(frozen=True)
class FamilyScope:
    identity: IdentityView
    timezone: str
    now: datetime

    @property
    def today(self) -> date:
        return self.now.astimezone(ZoneInfo(self.timezone)).date()


@dataclass(frozen=True)
class ListedObservations:
    observations: tuple[FamilyObservation, ...]
    next_cursor: str | None
    family: FamilyScope
    period: ObservationPeriod | None


def require_past_or_today(requested: date, today: date) -> None:
    if requested > today:
        raise invalid_field("date", "观察日期不能晚于家庭今天")


class Observations:
    def __init__(self, access: ProductAccess) -> None:
        self.access = access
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
        except (OSError, sqlite3.Error, RecoveryError, ValueError):
            raise ProductError(503, "SERVICE_UNAVAILABLE", "暂时无法核对家庭观察，请稍后重试", retryable=True) from None

    def authorize(self, conn: sqlite3.Connection, session: ActiveSession, child_id: UUID) -> FamilyScope:
        now = self.access.clock()
        identity = self.access.identities.current_identity(conn, session, now)
        child = guardian_authority(conn, self.access.settings, identity, str(child_id), identity.user_id, now)
        require_open(conn, str(child_id))
        return FamilyScope(identity, child.activity.timezone, now)

    def list(self, session: ActiveSession, child_id: UUID, filters: ObservationFilter) -> ListedObservations:
        with self.transaction() as conn:
            family = self.authorize(conn, session, child_id)
            period = filters.period(family.today, family.timezone)
            scope = ObservationScope(
                actor_id=UUID(family.identity.user_id),
                child_id=child_id,
                start=period.start if period else filters.start,
                end=period.end if period else filters.end,
            )
            observations, following = page(conn, scope, filters.limit, filters.cursor)
            return ListedObservations(observations, following, family, period)

    def read(self, session: ActiveSession, child_id: UUID, observation_id: UUID) -> FamilyObservation:
        with self.transaction() as conn:
            self.authorize(conn, session, child_id)
            return find(conn, child_id, observation_id)

    def create(
        self,
        session: ActiveSession,
        child_id: UUID,
        body: ObservationInput,
        key: UUID,
        request_id: str,
    ) -> FamilyObservation:
        with self.transaction(write=True) as conn:
            family = self.authorize(conn, session, child_id)
            digest = secret_digest(f"create:{body.model_dump_json(by_alias=True)}")
            prior = operation_receipt(conn, family.identity, child_id, key, digest)
            if prior is not None:
                return prior
            require_past_or_today(body.date, family.today)
            observation = FamilyObservation(
                observation_id=uuid4(),
                child_id=child_id,
                author_id=UUID(family.identity.user_id),
                date=body.date,
                text=body.text,
                revision=1,
            )
            conn.execute(
                "INSERT INTO product_family_observations "
                "(observation_id,child_id,author_id,observed_date,text,revision) "
                "VALUES (?,?,?,?,?,?)",
                (
                    str(observation.observation_id),
                    str(child_id),
                    str(observation.author_id),
                    observation.date.isoformat(),
                    observation.text,
                    observation.revision,
                ),
            )
            save_receipt(conn, family.identity, observation, key, digest, request_id, family.now)
            return observation

    def edit(
        self,
        session: ActiveSession,
        child_id: UUID,
        observation_id: UUID,
        body: ObservationEdit,
        key: UUID,
        request_id: str,
    ) -> FamilyObservation:
        with self.transaction(write=True) as conn:
            family = self.authorize(conn, session, child_id)
            digest = secret_digest(f"edit:{observation_id}:{body.model_dump_json(by_alias=True)}")
            prior = operation_receipt(conn, family.identity, child_id, key, digest)
            if prior is not None:
                return prior
            current = find(conn, child_id, observation_id)
            if str(current.author_id) != family.identity.user_id:
                raise ProductError(403, "GRANT_DENIED", "只能修订本人填写的家庭观察")
            if body.expected_revision != current.revision:
                raise ProductError(
                    409,
                    "REVISION_CONFLICT",
                    "观察已经更新，请先核对当前记录",
                    current_revision=current.revision,
                )
            require_past_or_today(body.date, family.today)
            updated = current.model_copy(
                update={"date": body.date, "text": body.text, "revision": current.revision + 1}
            )
            stored = conn.execute(
                "UPDATE product_family_observations SET observed_date=?,text=?,revision=? "
                "WHERE child_id=? AND observation_id=? AND revision=?",
                (
                    updated.date.isoformat(),
                    updated.text,
                    updated.revision,
                    str(child_id),
                    str(observation_id),
                    current.revision,
                ),
            ).rowcount
            if stored != 1:
                raise sqlite3.IntegrityError("家庭观察没有保存在已核对的版本上")
            save_receipt(conn, family.identity, updated, key, digest, request_id, family.now)
            return updated
