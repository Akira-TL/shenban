import base64
import binascii
import sqlite3
import unicodedata
from dataclasses import dataclass
from datetime import date
from typing import Literal, Self
from uuid import UUID

from pydantic import FiniteFloat

from shenban.product.access import ProductAccess
from shenban.product.children.age import age_in_timezone
from shenban.product.children.models import Gender
from shenban.product.database import connect
from shenban.product.errors import ApiModel, FieldError, ProductError
from shenban.product.grants.access import ChildResource, GrantAccess
from shenban.product.grants.models import DataOrigin, GrantScope, SubjectType
from shenban.product.grants.store import load_record
from shenban.product.identity.models import ActiveSession, IdentityView, MembershipView, Role
from shenban.product.organization_groups.store import group_has_child, require_group
from shenban.product.organizations.mutations.models import MemberRecord
from shenban.product.organizations.mutations.policy import require_activation
from shenban.product.organizations.mutations.store import read_member

DIRECTORY_ROLES = (Role.THERAPIST, Role.TEACHER, Role.COLLABORATOR)
CHILD_ROWS = """
SELECT c.child_id, c.nickname, c.birth_date, c.age_years, c.gender, c.status,
       c.revision, c.data_origin, c.created_at, f.timezone
FROM product_children c JOIN product_families f ON f.family_id = c.owner_family_id
WHERE c.status = 'active' AND c.data_origin = ? AND EXISTS (
    SELECT 1 FROM product_grants g WHERE g.child_id = c.child_id AND g.status = 'active'
    AND ((g.subject_type = 'organization' AND g.subject_id = ?)
         OR (g.subject_type = 'person' AND g.subject_id = ?))
)
"""


class StaffChildView(ApiModel):
    child_id: str
    nickname: str
    age_years: int | None
    gender: Gender
    status: Literal["active", "archived"]
    revision: int
    data_origin: DataOrigin
    scopes: tuple[GrantScope, ...]


class StaffChildCursor(ApiModel):
    actor_id: UUID
    org_id: UUID
    query: str
    created_at: FiniteFloat
    child_id: UUID
    group_id: UUID | None = None

    def encode(self) -> str:
        return base64.urlsafe_b64encode(self.model_dump_json(by_alias=True).encode()).decode().rstrip("=")

    @classmethod
    def decode(cls, value: str | None, actor_id: str, org_id: str, query: str, group_id: UUID | None) -> Self | None:
        if value is None:
            return None
        try:
            raw = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
            position = cls.model_validate_json(raw)
            if (str(position.actor_id), str(position.org_id), position.query, position.group_id) != (
                actor_id,
                org_id,
                query,
                group_id,
            ):
                raise ValueError
            return position
        except (ValueError, binascii.Error):
            raise ProductError(
                422,
                "VALIDATION_FAILED",
                "列表位置无效，请重新加载列表",
                (FieldError(field="cursor", code="INVALID_FIELD", message="列表位置与账号、机构或查询不一致"),),
            ) from None


@dataclass(frozen=True)
class StaffChildPage:
    children: tuple[StaffChildView, ...]
    next_cursor: str | None


@dataclass(frozen=True)
class AuthorizedTrainingChild:
    child_id: UUID
    timezone: str
    scopes: tuple[GrantScope, ...]


class StaffChildDirectory:
    def __init__(self, access: ProductAccess) -> None:
        self.settings, self.clock, self.identities = access.settings, access.clock, access.identities
        self.grants = GrantAccess(self.settings, self.clock)

    def _member(
        self, connection: sqlite3.Connection, session: ActiveSession, org_id: str
    ) -> tuple[IdentityView, MemberRecord]:
        now = self.clock()
        identity = self.identities.current_identity(connection, session, now)
        member = next((value for value in identity.memberships if value.org_id == org_id), None)
        if (
            Role.CHILD in session.identity.roles
            or Role.CHILD in identity.roles
            or member is None
            or member.role not in DIRECTORY_ROLES
            or member.status != "active"
        ):
            raise self.grants.denied()
        try:
            record = read_member(connection, org_id, member.membership_id, now)
            require_activation(connection, record, now)
        except ProductError as error:
            if error.status not in (404, 409):
                raise
            raise self.grants.denied() from None
        if (record.data_origin == "synthetic") != (identity.identity_provider == "local_research"):
            raise self.grants.denied()
        return identity, record

    def _scopes(
        self,
        connection: sqlite3.Connection,
        identity: IdentityView,
        member: MembershipView,
        resource: ChildResource,
        *,
        requested: tuple[GrantScope, ...] = (),
    ) -> tuple[GrantScope, ...]:
        subjects: tuple[tuple[SubjectType, str], ...] = (("person", identity.user_id), ("organization", member.org_id))
        scopes: set[GrantScope] = set()
        for subject_type, subject_id in subjects:
            record = load_record(connection, resource.child_id, subject_type, subject_id)
            if record is None or record.status != "active" or record.authorization is None:
                continue
            if record.authorization.org_id != member.org_id:
                continue
            for scope in record.authorization.scopes:
                if scope in scopes or scope not in member.actions or (requested and scope not in requested):
                    continue
                try:
                    self.grants.for_identity(
                        connection,
                        identity,
                        resource,
                        scope,
                        "service",
                        member.org_id,
                        required_grant_id=record.grant_id,
                    )
                except ProductError as error:
                    if error.status not in (403, 404):
                        raise
                else:
                    scopes.add(scope)
        return tuple(sorted(scopes))

    def _project(
        self, connection: sqlite3.Connection, identity: IdentityView, member: MemberRecord, row: sqlite3.Row
    ) -> StaffChildView | None:
        resource = ChildResource(row["child_id"], row["child_id"], member.data_origin, True)
        scopes = self._scopes(connection, identity, member.view, resource)
        if not scopes:
            return None
        age = row["age_years"]
        if row["birth_date"] is not None:
            age = age_in_timezone(date.fromisoformat(row["birth_date"]), self.clock(), row["timezone"])
        return StaffChildView(
            child_id=resource.child_id,
            nickname=row["nickname"],
            age_years=age,
            gender=row["gender"],
            status=row["status"],
            revision=row["revision"],
            data_origin=resource.data_origin,
            scopes=scopes,
        )

    def list(
        self,
        session: ActiveSession,
        org_id: str,
        *,
        query: str,
        limit: int,
        cursor: str | None,
        group_id: UUID | None = None,
    ) -> StaffChildPage:
        query = unicodedata.normalize("NFC", query.strip())
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            identity, member = self._member(connection, session, org_id)
            if group_id is not None:
                require_group(connection, member.view, group_id)
            position = StaffChildCursor.decode(cursor, identity.user_id, org_id, query, group_id)
            timestamp = position.created_at if position is not None else None
            child_id = str(position.child_id) if position is not None else None
            candidates = connection.cursor()
            candidates.row_factory = sqlite3.Row
            rows = candidates.execute(
                CHILD_ROWS + " AND (instr(c.nickname, ?) > 0 OR instr(lower(c.child_id), lower(?)) > 0)"
                " AND (? IS NULL OR (c.created_at, c.child_id) < (?, ?))"
                " ORDER BY c.created_at DESC, c.child_id DESC",
                (member.data_origin, org_id, identity.user_id, query, query, timestamp, timestamp, child_id),
            )
            children: list[tuple[StaffChildView, float]] = []
            for row in rows:
                if group_id is not None and not group_has_child(connection, org_id, group_id, row["child_id"]):
                    continue
                child = self._project(connection, identity, member, row)
                if child is not None:
                    children.append((child, row["created_at"]))
                    if len(children) > limit:
                        break
            self.identities.current_identity(connection, session, self.clock())
        next_cursor = None
        if len(children) > limit:
            last, created_at = children[limit - 1]
            next_cursor = StaffChildCursor(
                actor_id=UUID(identity.user_id),
                org_id=UUID(org_id),
                query=query,
                created_at=created_at,
                child_id=UUID(last.child_id),
                group_id=group_id,
            ).encode()
        return StaffChildPage(tuple(child for child, _ in children[:limit]), next_cursor)

    def training_children(
        self, connection: sqlite3.Connection, session: ActiveSession, org_id: str, group_id: UUID | None
    ) -> tuple[MembershipView, tuple[AuthorizedTrainingChild, ...]]:
        return self.authorized_children(
            connection, session, org_id, group_id=group_id, requested=("progress.read", "plan.read", "plan.write")
        )

    def authorized_children(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        org_id: str,
        *,
        group_id: UUID | None = None,
        child_id: UUID | None = None,
        requested: tuple[GrantScope, ...] = (),
    ) -> tuple[MembershipView, tuple[AuthorizedTrainingChild, ...]]:
        identity, member = self._member(connection, session, org_id)
        if group_id is not None:
            require_group(connection, member.view, group_id)
        candidates = connection.cursor()
        candidates.row_factory = sqlite3.Row
        selected = str(child_id) if child_id is not None else None
        rows = candidates.execute(
            CHILD_ROWS + " AND (? IS NULL OR c.child_id=?)",
            (member.data_origin, org_id, identity.user_id, selected, selected),
        )
        children: list[AuthorizedTrainingChild] = []
        for row in rows:
            key = row["child_id"]
            if group_id is not None and not group_has_child(connection, org_id, group_id, key):
                continue
            resource = ChildResource(key, key, member.data_origin, True)
            scopes = self._scopes(connection, identity, member.view, resource, requested=requested)
            if scopes:
                children.append(AuthorizedTrainingChild(UUID(key), row["timezone"], scopes))
        self.identities.current_identity(connection, session, self.clock())
        return member.view, tuple(children)

    def get(
        self, session: ActiveSession, org_id: str, child_id: str, *, group_id: UUID | None = None
    ) -> StaffChildView:
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            identity, member = self._member(connection, session, org_id)
            if group_id is not None:
                require_group(connection, member.view, group_id)
                if not group_has_child(connection, org_id, group_id, child_id):
                    raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可访问的儿童档案")
            cursor = connection.cursor()
            cursor.row_factory = sqlite3.Row
            row = cursor.execute(
                CHILD_ROWS + " AND c.child_id = ?", (member.data_origin, org_id, identity.user_id, child_id)
            ).fetchone()
            if row is not None:
                child = self._project(connection, identity, member, row)
                if child is not None:
                    self.identities.current_identity(connection, session, self.clock())
                    return child
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有可访问的儿童档案")
