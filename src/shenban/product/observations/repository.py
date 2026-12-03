import sqlite3
from base64 import b64decode, urlsafe_b64encode
from datetime import date, datetime
from typing import Self
from uuid import UUID, uuid4

from shenban.product.audit_schema import AuditDiff
from shenban.product.errors import ApiModel, ProductError
from shenban.product.identity.models import IdentityView
from shenban.product.observations.models import FamilyObservation, invalid_field

OBSERVATION_COLUMNS = "observation_id,child_id,author_id,observed_date,text,revision"


class ObservationScope(ApiModel):
    actor_id: UUID
    child_id: UUID
    start: date | None
    end: date | None


class ObservationCursor(ApiModel):
    scope: ObservationScope
    date: date
    observation_id: UUID

    @classmethod
    def read(cls, value: str, scope: ObservationScope) -> Self:
        try:
            position = cls.model_validate_json(b64decode(value, altchars=b"-_", validate=True))
            if position.scope != scope:
                raise ValueError
            return position
        except ValueError:
            raise invalid_field("cursor", "分页范围已变化，请重新读取家庭观察") from None

    def encode(self) -> str:
        return urlsafe_b64encode(self.model_dump_json().encode()).decode()


def from_row(row: sqlite3.Row) -> FamilyObservation:
    return FamilyObservation(
        observation_id=row["observation_id"],
        child_id=row["child_id"],
        author_id=row["author_id"],
        date=row["observed_date"],
        text=row["text"],
        revision=row["revision"],
    )


def find(conn: sqlite3.Connection, child_id: UUID, observation_id: UUID) -> FamilyObservation:
    row = conn.execute(
        f"SELECT {OBSERVATION_COLUMNS} FROM product_family_observations WHERE child_id=? AND observation_id=?",
        (str(child_id), str(observation_id)),
    ).fetchone()
    if row is None:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前儿童可访问的家庭观察")
    return from_row(row)


def page(
    conn: sqlite3.Connection,
    scope: ObservationScope,
    limit: int,
    cursor: str | None,
) -> tuple[tuple[FamilyObservation, ...], str | None]:
    position = ObservationCursor.read(cursor, scope) if cursor is not None else None
    before = position.date.isoformat() if position else None
    before_id = str(position.observation_id) if position else None
    start = scope.start.isoformat() if scope.start else None
    end = scope.end.isoformat() if scope.end else None
    rows = conn.execute(
        f"SELECT {OBSERVATION_COLUMNS} FROM product_family_observations WHERE child_id=? "
        "AND (? IS NULL OR observed_date>=?) AND (? IS NULL OR observed_date<=?) "
        "AND (? IS NULL OR (observed_date,observation_id)<(?,?)) "
        "ORDER BY observed_date DESC,observation_id DESC LIMIT ?",
        (str(scope.child_id), start, start, end, end, before, before, before_id, limit + 1),
    ).fetchall()
    observations = tuple(from_row(row) for row in rows[:limit])
    following = None
    if len(rows) > limit:
        last = observations[-1]
        following = ObservationCursor(scope=scope, date=last.date, observation_id=last.observation_id).encode()
    return observations, following


def operation_receipt(
    conn: sqlite3.Connection,
    identity: IdentityView,
    child_id: UUID,
    key: UUID,
    digest: str,
) -> FamilyObservation | None:
    row = conn.execute(
        "SELECT child_id,identity_provider,identity_subject,request_digest,response_json "
        "FROM product_family_observation_operations WHERE actor_id=? AND operation_id=?",
        (identity.user_id, str(key)),
    ).fetchone()
    if row is None:
        return None
    if tuple(row)[:4] != (str(child_id), identity.identity_provider, identity.identity_subject, digest):
        raise ProductError(409, "IDEMPOTENCY_MISMATCH", "此操作编号已用于其他家庭观察提交")
    return FamilyObservation.model_validate_json(row["response_json"])


def save_receipt(
    conn: sqlite3.Connection,
    identity: IdentityView,
    observation: FamilyObservation,
    key: UUID,
    digest: str,
    request_id: str,
    now: datetime,
) -> None:
    conn.execute(
        "INSERT INTO product_family_observation_operations "
        "(child_id,actor_id,operation_id,identity_provider,identity_subject,request_digest,response_json) "
        "VALUES (?,?,?,?,?,?,?)",
        (
            str(observation.child_id),
            identity.user_id,
            str(key),
            identity.identity_provider,
            identity.identity_subject,
            digest,
            observation.model_dump_json(by_alias=True),
        ),
    )
    action = "family_observation.created" if observation.revision == 1 else "family_observation.updated"
    conn.execute(
        "INSERT INTO product_audit_events (audit_id,actor_id,child_id,resource_type,resource_id,"
        "action,diff,purpose,request_id,server_time,result) "
        "VALUES (?,?,?,'family_observation',?,?,?,'service',?,?,'success')",
        (
            str(uuid4()),
            identity.user_id,
            str(observation.child_id),
            str(observation.observation_id),
            action,
            AuditDiff(fields=("date", "text"), revision=observation.revision).model_dump_json(),
            request_id,
            now.timestamp(),
        ),
    )
