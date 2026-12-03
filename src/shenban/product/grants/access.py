import sqlite3
from dataclasses import dataclass
from datetime import datetime

from shenban.product.children.models import ConsentPurpose
from shenban.product.database import Clock, ProductSettings
from shenban.product.errors import ApiModel, ProductError
from shenban.product.grants.consents import current_consents, effective_purposes
from shenban.product.grants.models import DataOrigin, GrantRecord, GrantScope, PurposeConsent
from shenban.product.grants.ownership import owner_scope, require_record_owner
from shenban.product.grants.policy import GrantAuthority
from shenban.product.grants.store import load_record
from shenban.product.identity.models import ActiveSession, IdentityView, MembershipView, Role
from shenban.product.organization_groups.store import member_has_child
from shenban.product.organizations.mutations.policy import require_activation
from shenban.product.organizations.mutations.store import read_member


@dataclass(frozen=True)
class ChildResource:
    resource_id: str
    child_id: str
    data_origin: DataOrigin
    available: bool


class GrantPermit(ApiModel):
    actor_id: str
    identity_provider: str
    identity_subject: str
    resource_id: str
    child_id: str
    data_origin: DataOrigin
    scope: GrantScope
    purpose: ConsentPurpose
    org_id: str | None
    membership_id: str | None
    membership_revision: int | None
    relationship_id: str
    relationship_revision: int
    grant_id: str | None
    grant_version: int | None
    consent_bindings: tuple[PurposeConsent, ...]


class GrantAccess:
    def __init__(self, settings: ProductSettings, clock: Clock) -> None:
        self.settings, self.clock = settings, clock
        self.authority = GrantAuthority(settings, clock)
        self.identities = self.authority.identities

    @staticmethod
    def denied() -> ProductError:
        return ProductError(403, "GRANT_DENIED", "当前身份、机构、授权范围或用途已不允许访问这项资料")

    def require(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        resource: ChildResource,
        scope: GrantScope,
        purpose: ConsentPurpose,
        org_id: str | None = None,
    ) -> GrantPermit:
        identity = self.identities.current_identity(connection, session, self.clock())
        permit = self.for_identity(connection, identity, resource, scope, purpose, org_id)
        self.identities.current_identity(connection, session, self.clock())
        return permit

    def resource(self, connection: sqlite3.Connection, resource: ChildResource) -> None:
        row = connection.execute(
            "SELECT status, data_origin FROM product_children WHERE child_id = ?", (resource.child_id,)
        ).fetchone()
        if (
            not resource.available
            or row is None
            or row[0] != "active"
            or row[1] != resource.data_origin
            or (resource.data_origin == "synthetic" and not self.settings.allow_synthetic_data)
        ):
            raise ProductError(404, "RESOURCE_NOT_FOUND", "资料不存在、已失效或不可访问")

    def member(
        self,
        connection: sqlite3.Connection,
        identity: IdentityView,
        org_id: str,
        resource: ChildResource,
        scope: GrantScope,
        now: datetime,
    ) -> MembershipView:
        member = next((item for item in identity.memberships if item.org_id == org_id), None)
        if (
            member is None
            or member.status != "active"
            or member.expires_at <= now
            or scope not in member.actions
            or not member_has_child(connection, member, resource.child_id)
            or (scope == "assessment.write" and member.role != Role.THERAPIST)
        ):
            raise self.denied()
        stored = read_member(connection, org_id, member.membership_id, now)
        if stored.data_origin != resource.data_origin:
            raise self.denied()
        try:
            require_activation(connection, stored, now)
        except ProductError:
            raise self.denied() from None
        return member

    def for_identity(
        self,
        connection: sqlite3.Connection,
        identity: IdentityView,
        resource: ChildResource,
        scope: GrantScope,
        purpose: ConsentPurpose,
        org_id: str | None,
        required_grant_id: str | None = None,
        *,
        organization_only: bool = False,
    ) -> GrantPermit:
        self.resource(connection, resource)
        if (resource.data_origin == "synthetic") != (identity.identity_provider == "local_research"):
            raise self.denied()
        assessment = scope == "assessment.write"
        if assessment and purpose != "service":
            raise self.denied()
        now = self.clock()
        if Role.GUARDIAN in identity.roles and required_grant_id is None and not organization_only and not assessment:
            try:
                owner = owner_scope(connection, self.settings, identity, resource.child_id, now)
            except ProductError as error:
                if error.status not in (403, 404):
                    raise
            else:
                consents = current_consents(connection, identity.user_id, resource.child_id, resource.data_origin, now)
                bindings = tuple(item for item in consents if item.purpose in ("service", purpose))
                if {item.purpose for item in bindings} != {"service", purpose}:
                    raise self.denied()
                return GrantPermit(
                    actor_id=identity.user_id,
                    identity_provider=identity.identity_provider,
                    identity_subject=identity.identity_subject,
                    resource_id=resource.resource_id,
                    child_id=resource.child_id,
                    data_origin=resource.data_origin,
                    scope=scope,
                    purpose=purpose,
                    org_id=None,
                    membership_id=None,
                    membership_revision=None,
                    relationship_id=owner.relationship_id,
                    relationship_revision=owner.relationship_revision,
                    grant_id=None,
                    grant_version=None,
                    consent_bindings=tuple(sorted(bindings, key=lambda x: x.purpose)),
                )
        if org_id is None:
            raise self.denied()
        member = self.member(connection, identity, org_id, resource, scope, now)
        records = (
            load_record(connection, resource.child_id, "person", identity.user_id),
            load_record(connection, resource.child_id, "organization", org_id),
        )
        unavailable: ProductError | None = None
        for record in records:
            if record is None or (required_grant_id is not None and required_grant_id != record.grant_id):
                continue
            try:
                return self.shared(connection, identity, resource, record, member, scope, purpose)
            except ProductError as error:
                if error.status == 503:
                    unavailable = error
                elif error.status not in (401, 403, 404, 409):
                    raise
        raise unavailable or self.denied()

    def shared(
        self,
        connection: sqlite3.Connection,
        identity: IdentityView,
        resource: ChildResource,
        record: GrantRecord,
        member: MembershipView,
        scope: GrantScope,
        purpose: ConsentPurpose,
    ) -> GrantPermit:
        authorization = record.authorization
        if (
            record.status != "active"
            or authorization is None
            or authorization.org_id != member.org_id
            or authorization.expires_at <= self.clock()
            or scope not in authorization.scopes
            or purpose not in authorization.purposes
        ):
            raise self.denied()
        guardian = self.identities.identity(connection, record.guardian_id, now=self.clock())
        owner = owner_scope(connection, self.settings, guardian, resource.child_id, self.clock())
        require_record_owner(owner, record)
        policy = self.authority.context(connection, owner, record.subject_type, record.subject_id, member.org_id)
        rule = next((item for item in policy.roles if item.role == member.role), None)
        if (
            policy.policy_version != record.policy.policy_version
            or rule is None
            or scope not in rule.scopes
            or scope not in policy.scopes
            or purpose not in policy.purposes
        ):
            raise self.denied()
        now = self.clock()
        identity = self.identities.identity(connection, identity.user_id, now=now)
        current_member = self.member(connection, identity, member.org_id, resource, scope, now)
        current = current_consents(connection, record.guardian_id, resource.child_id, resource.data_origin, now)
        if purpose not in effective_purposes(authorization, current) or authorization.expires_at <= now:
            raise self.denied()
        bindings = tuple(item for item in authorization.purpose_consents if item.purpose in ("service", purpose))
        return GrantPermit(
            actor_id=identity.user_id,
            identity_provider=identity.identity_provider,
            identity_subject=identity.identity_subject,
            resource_id=resource.resource_id,
            child_id=resource.child_id,
            data_origin=resource.data_origin,
            scope=scope,
            purpose=purpose,
            org_id=current_member.org_id,
            membership_id=current_member.membership_id,
            membership_revision=current_member.revision,
            relationship_id=owner.relationship_id,
            relationship_revision=owner.relationship_revision,
            grant_id=record.grant_id,
            grant_version=record.grant_version,
            consent_bindings=tuple(sorted(bindings, key=lambda x: x.purpose)),
        )

    def require_task(
        self,
        connection: sqlite3.Connection,
        snapshot: GrantPermit,
        resource: ChildResource,
    ) -> GrantPermit:
        identity = self.identities.identity(connection, snapshot.actor_id, now=self.clock())
        if (identity.identity_provider, identity.identity_subject) != (
            snapshot.identity_provider,
            snapshot.identity_subject,
        ):
            raise self.denied()
        current = self.for_identity(
            connection, identity, resource, snapshot.scope, snapshot.purpose, snapshot.org_id, snapshot.grant_id
        )
        if current != snapshot:
            raise self.denied()
        return current
