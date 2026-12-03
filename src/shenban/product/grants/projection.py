import sqlite3
from datetime import datetime

from shenban.product.errors import ProductError
from shenban.product.grants.consents import current_consents, effective_purposes
from shenban.product.grants.models import EffectiveGrantStatus, GrantPolicy, GrantRecord, GrantScope, GrantView
from shenban.product.grants.ownership import GrantOwner, require_record_owner
from shenban.product.grants.policy import GrantAuthority
from shenban.product.grants.store import recorded_revocation_id
from shenban.product.organization_groups.store import member_has_child
from shenban.product.organizations.mutations.store import read_member


def policy_scopes(
    connection: sqlite3.Connection,
    policy: GrantPolicy,
    child_id: str,
    now: datetime,
) -> set[GrantScope]:
    allowed = set(policy.scopes)
    if policy.subject.role is None:
        return allowed
    rule = next((item for item in policy.roles if item.role == policy.subject.role), None)
    if rule is None or policy.subject.membership_id is None:
        return set()
    stored = read_member(connection, policy.subject.org_id, policy.subject.membership_id, now)
    member = stored.view
    if (
        member.status != "active"
        or member.expires_at <= now
        or member.role != policy.subject.role
        or stored.data_origin != policy.data_origin
        or not member_has_child(connection, member, child_id)
    ):
        return set()
    return allowed & set(rule.scopes) & set(member.actions)


def project(
    connection: sqlite3.Connection,
    authority: GrantAuthority,
    owner: GrantOwner,
    record: GrantRecord,
    now: datetime,
) -> GrantView:
    require_record_owner(owner, record)
    authorization = record.authorization
    purposes = effective_purposes(
        authorization, current_consents(connection, record.guardian_id, record.child_id, record.data_origin, now)
    )
    scopes: tuple[GrantScope, ...] = ()
    subject = record.subject
    if record.status == "active" and authorization is not None and authorization.expires_at > now and purposes:
        try:
            policy = authority.context(connection, owner, record.subject_type, record.subject_id, authorization.org_id)
            subject = policy.subject
            allowed = policy_scopes(connection, policy, record.child_id, authority.clock())
        except ProductError as error:
            if error.status not in (401, 403, 404, 409, 503):
                raise
        else:
            if policy.policy_version == record.policy.policy_version:
                scopes = tuple(scope for scope in authorization.scopes if scope in allowed)
                purposes = tuple(purpose for purpose in purposes if purpose in policy.purposes)
    effective_status: EffectiveGrantStatus = record.status
    if effective_status == "active" and (not scopes or "service" not in purposes):
        effective_status = "blocked"
        scopes, purposes = (), ()
    return GrantView(
        **record.configuration.model_dump(),
        grant_id=record.grant_id,
        child_id=record.child_id,
        guardian_id=record.guardian_id,
        subject_type=record.subject_type,
        subject_id=record.subject_id,
        subject=subject,
        authorization=authorization,
        status=record.status,
        effective_status=effective_status,
        effective_scopes=scopes,
        effective_purposes=purposes,
        needs_confirmation=(
            record.status == "configured" or (record.status == "active" and authorization != record.configuration)
        ),
        revision=record.revision,
        grant_version=record.grant_version,
        revocation_event_id=recorded_revocation_id(connection, record),
        policy_version=record.policy.policy_version,
        created_at=record.created_at,
        updated_at=record.updated_at,
        data_origin=record.data_origin,
    )
