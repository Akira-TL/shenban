import sqlite3
from datetime import datetime

from shenban.product.errors import ProductError
from shenban.product.grants.consents import current_consents, effective_purposes
from shenban.product.grants.models import EffectiveGrantStatus, GrantRecord, GrantScope, GrantView
from shenban.product.grants.ownership import GrantOwner, require_record_owner
from shenban.product.grants.policy import GrantAuthority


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
    if record.status == "active" and authorization is not None and authorization.expires_at > now and purposes:
        try:
            policy = authority.context(connection, owner, record.subject_type, record.subject_id, authorization.org_id)
        except ProductError as error:
            if error.status not in (401, 403, 404, 409, 503):
                raise
        else:
            if policy.policy_version == record.policy.policy_version:
                allowed = set(policy.scopes)
                if policy.subject.role is not None:
                    rule = next((item for item in policy.roles if item.role == policy.subject.role), None)
                    allowed &= set(rule.scopes) if rule is not None else set()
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
        subject=record.subject,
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
        policy_version=record.policy.policy_version,
        created_at=record.created_at,
        updated_at=record.updated_at,
        data_origin=record.data_origin,
    )
