import sqlite3
from datetime import datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.errors import FieldError, ProductError
from shenban.product.grants.ownership import owner_scope
from shenban.product.grants.policy import GrantAuthority
from shenban.product.grants.projection import project
from shenban.product.grants.store import load_record
from shenban.product.identity.models import ActiveSession, Role
from shenban.product.identity.store import secret_digest
from shenban.product.organization_groups.models import GroupView, OrganizationGroupList, SaveGroup
from shenban.product.organization_groups.schema import SCHEMA
from shenban.product.organization_groups.store import (
    GroupOperation,
    configured_children,
    group,
    missing_group,
    organization_groups,
    organization_timezone,
    read_operation,
    require_new_group_id,
    save_operation,
    set_children,
    write_group,
)
from shenban.product.organizations.mutations.models import MemberRecord
from shenban.product.organizations.mutations.policy import require_activation
from shenban.product.organizations.mutations.store import read_member

DIRECTORY_ROLES = (Role.ADMIN, Role.COLLABORATOR, Role.TEACHER, Role.THERAPIST)


def group_denied() -> ProductError:
    return ProductError(403, "GRANT_DENIED", "当前账号没有可访问的机构班组范围")


def child_unavailable() -> ProductError:
    return ProductError(
        404,
        "RESOURCE_NOT_FOUND",
        "部分儿童不在当前机构可配置的范围内",
        (FieldError(field="childIds", code="INVALID_FIELD", message="请核对当前机构的儿童授权"),),
    )


class OrganizationGroups:
    def __init__(self, access: ProductAccess) -> None:
        self.settings, self.clock, self.identities = access.settings, access.clock, access.identities
        self.authority = GrantAuthority(self.settings, self.clock)
        with connect(self.settings) as conn:
            conn.executescript(SCHEMA)

    def _member(
        self, conn: sqlite3.Connection, session: ActiveSession, org_id: str, now: datetime, *, write: bool = False
    ) -> MemberRecord:
        identity = self.identities.current_identity(conn, session, now)
        member = next((value for value in identity.memberships if value.org_id == org_id), None)
        if (
            Role.CHILD in session.identity.roles
            or Role.CHILD in identity.roles
            or member is None
            or member.status != "active"
            or member.role not in DIRECTORY_ROLES
            or not member.resources
        ):
            raise group_denied()
        if write and (
            member.role != Role.ADMIN or "members.update" not in member.actions or org_id not in member.resources
        ):
            raise group_denied()
        try:
            stored = read_member(conn, org_id, member.membership_id, now)
            require_activation(conn, stored, now)
        except ProductError as error:
            if error.status not in (404, 409):
                raise
            raise group_denied() from None
        if (stored.data_origin == "synthetic") != (identity.identity_provider == "local_research") or (
            stored.data_origin == "synthetic" and not self.settings.allow_synthetic_data
        ):
            raise group_denied()
        return stored

    def _child_source(self, conn: sqlite3.Connection, member: MemberRecord, child_id: str) -> str:
        org_id = member.view.org_id
        record = load_record(conn, child_id, "organization", org_id)
        now = self.clock()
        if (
            record is None
            or record.status != "active"
            or record.data_origin != member.data_origin
            or record.authorization is None
            or record.authorization.org_id != org_id
            or record.authorization.expires_at <= now
        ):
            raise child_unavailable()
        try:
            guardian = self.identities.identity(conn, record.guardian_id, now=now)
            owner = owner_scope(conn, self.settings, guardian, child_id, now)
            view = project(conn, self.authority, owner, record, now)
        except ProductError as error:
            if error.status not in (401, 403, 404):
                raise
            raise child_unavailable() from None
        if view.effective_status != "active":
            raise child_unavailable()
        return record.grant_id

    def list(self, session: ActiveSession, org_id: str) -> OrganizationGroupList:
        with connect(self.settings) as conn:
            conn.execute("BEGIN")
            now = self.clock()
            member = self._member(conn, session, org_id, now).view
            name = conn.execute("SELECT name FROM product_organizations WHERE org_id = ?", (org_id,)).fetchone()[0]
            timezone = organization_timezone(conn, org_id)
            return OrganizationGroupList(
                org_id=org_id,
                name=name,
                timezone=timezone,
                today=now.astimezone(ZoneInfo(timezone)).date(),
                groups=organization_groups(conn, org_id, member.resources),
            )

    def save(
        self, session: ActiveSession, org_id: str, group_id: UUID, body: SaveGroup, key: str, request_id: str
    ) -> GroupOperation:
        key_digest, request_digest = secret_digest(key), secret_digest(body.model_dump_json(by_alias=True))
        with connect(self.settings) as conn:
            conn.execute("BEGIN IMMEDIATE")
            member = self._member(conn, session, org_id, self.clock(), write=True)
            cached = read_operation(conn, member.view, group_id, key_digest, request_digest)
            if cached is not None:
                return cached
            before = group(conn, org_id, group_id)
            if before is None:
                if body.expected_revision != 0:
                    raise missing_group()
                require_new_group_id(conn, group_id)
            elif before.revision != body.expected_revision:
                raise ProductError(
                    409, "REVISION_CONFLICT", "班组版本已有变化，请保留草稿并重新读取", current_revision=before.revision
                )
            child_ids = tuple(str(child_id) for child_id in body.child_ids)
            sources = tuple((child_id, self._child_source(conn, member, child_id)) for child_id in child_ids)
            fields = tuple(
                field
                for field, changed in (
                    ("name", before is None or before.name != body.name),
                    ("childIds", before is None or child_ids != configured_children(conn, group_id)),
                )
                if changed
            )
            now = self.clock()
            member = self._member(conn, session, org_id, now, write=True)
            revision = body.expected_revision + 1 if fields else body.expected_revision
            result = GroupView(group_id=group_id, name=body.name, revision=revision)
            if fields:
                write_group(conn, member.view, result, fields, request_id, now)
                if "childIds" in fields:
                    set_children(conn, group_id, sources)
            return save_operation(conn, member.view, result, key_digest, request_digest)
