import secrets
import sqlite3
from datetime import datetime, timedelta
from uuid import UUID

from pydantic import Field

from shenban.product.access import ProductAccess
from shenban.product.deletion_requests.models import (
    PreviewRequest,
    ResourceType,
    VerifiedDeletion,
    VerifyDeletion,
    VoiceErasurePlan,
)
from shenban.product.deletion_requests.targets import fingerprint
from shenban.product.deletion_requests.verification.gateway import DeletionVerificationBinding, verify_formal_deletion
from shenban.product.deletion_requests.verification.policy import FormalDeletionApproval, formal_deletion_approval
from shenban.product.deletion_requests.whole_child import require_open
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.expression_sessions.repository import transaction
from shenban.product.grants.ownership import GrantOwner, require_owner
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import consume_credential, secret_digest

LOCAL_TYPES: tuple[ResourceType, ...] = (
    "expression_records",
    "recordings",
    "recognition_profiles",
    "voice_profiles",
    "child_profile",
)


class ProofBinding(FrozenModel):
    provider: str
    subject: str
    actor_id: str
    session_id: str
    relationship_id: str
    relationship_revision: int
    data_origin: str
    scope: PreviewRequest
    targets_digest: str
    approval_digest: str | None = Field(default=None, exclude_if=lambda value: value is None)


def binding(
    connection: sqlite3.Connection,
    owner: GrantOwner,
    session: ActiveSession,
    scope: PreviewRequest,
    voices: VoiceErasurePlan | None = None,
    *,
    approval: FormalDeletionApproval | None = None,
) -> str:
    value = ProofBinding(
        provider=owner.identity.identity_provider,
        subject=owner.identity.identity_subject,
        actor_id=owner.identity.user_id,
        session_id=session.session_id,
        relationship_id=owner.relationship_id,
        relationship_revision=owner.relationship_revision,
        data_origin=owner.data_origin,
        scope=scope,
        targets_digest=fingerprint(connection, scope, voices),
        approval_digest=secret_digest(approval.model_dump_json()) if approval is not None else None,
    )
    return secret_digest(value.model_dump_json())


def available_types(access: ProductAccess, owner: GrantOwner, now: datetime) -> tuple[ResourceType, ...]:
    if local_disposal(access, owner):
        return LOCAL_TYPES
    try:
        return formal_approval(access, owner, now).resource_types
    except ProductError:
        return ()


def local_disposal(access: ProductAccess, owner: GrantOwner) -> bool:
    return (
        access.settings.allow_synthetic_data
        and owner.data_origin == "synthetic"
        and owner.identity.identity_provider == "local_research"
    )


def formal_approval(access: ProductAccess, owner: GrantOwner, now: datetime) -> FormalDeletionApproval:
    settings = access.settings
    if not (settings.guardian_gateway_url and settings.guardian_gateway_token and settings.erasure_ledger_path):
        raise ProductError(503, "SERVICE_UNAVAILABLE", "正式资料处置需要监护验证渠道与独立删除清单")
    return formal_deletion_approval(owner, now)


def verify_scope(
    access: ProductAccess, owner: GrantOwner, scope: PreviewRequest, now: datetime
) -> FormalDeletionApproval | None:
    approval = None if local_disposal(access, owner) else formal_approval(access, owner, now)
    supported = LOCAL_TYPES if approval is None else approval.resource_types
    if any(resource not in supported for resource in scope.resource_types):
        raise ProductError(409, "DELETION_SCOPE_UNAVAILABLE", "所选资料的实际处置流程尚未就绪")
    return approval


def scope_for(request: PreviewRequest) -> PreviewRequest:
    if request.voice_plan is not None:
        raise ProductError(422, "VALIDATION_FAILED", "声线处置清单由服务端核对并保存")
    return PreviewRequest(
        child_id=request.child_id,
        resource_types=tuple(sorted(request.resource_types)),
        voice_version_id=request.voice_version_id,
    )


def issue_proof(connection: sqlite3.Connection, digest: str, expiry: datetime, now: datetime) -> VerifiedDeletion:
    if expiry <= now:
        raise ProductError(403, "DELETION_PROOF_INVALID", "再次核验凭证已过期")
    reference = secrets.token_urlsafe(32)
    connection.execute("DELETE FROM product_data_deletion_proofs WHERE expires_at<=?", (now.timestamp(),))
    connection.execute(
        "INSERT INTO product_data_deletion_proofs VALUES (?,?,?,NULL)",
        (secret_digest(reference), digest, expiry.timestamp()),
    )
    return VerifiedDeletion(guardian_proof_ref=reference, valid_until=expiry)


def verification_owner(
    connection: sqlite3.Connection, access: ProductAccess, session: ActiveSession, scope: PreviewRequest, now: datetime
) -> GrantOwner:
    owner = require_owner(
        connection, access.settings, access.identities, session, str(scope.child_id), now, include_archived=True
    )
    require_open(connection, str(scope.child_id))
    return owner


def verify(access: ProductAccess, session: ActiveSession, request: VerifyDeletion) -> VerifiedDeletion:
    scope = scope_for(request)
    ttl = timedelta(seconds=access.settings.credential_ttl_seconds)
    with transaction(access.settings, write=True) as connection:
        now = access.clock()
        owner = verification_owner(connection, access, session, scope, now)
        approval = verify_scope(access, owner, scope, now)
        digest = binding(connection, owner, session, scope, approval=approval)
        if approval is None:
            if consume_credential(connection, request.credential, now, user_id=owner.identity.user_id) is None:
                raise ProductError(403, "DELETION_PROOF_INVALID", "再次核验凭证无效、已使用或已过期")
            return issue_proof(connection, digest, min(session.expires_at, now + ttl), now)

    gateway_binding = DeletionVerificationBinding(
        guardian_id=UUID(owner.identity.user_id),
        child_id=scope.child_id,
        identity_provider=owner.identity.identity_provider,
        identity_subject=owner.identity.identity_subject,
        session_id=UUID(session.session_id),
        relationship_id=UUID(owner.relationship_id),
        relationship_revision=owner.relationship_revision,
        scope_digest=digest,
        approval_ref=approval.approval_ref,
        policy_revision=approval.policy_revision,
    )
    evidence = verify_formal_deletion(access, gateway_binding, request.credential)
    with transaction(access.settings, write=True) as connection:
        now = access.clock()
        owner = verification_owner(connection, access, session, scope, now)
        current = verify_scope(access, owner, scope, now)
        if current is None or binding(connection, owner, session, scope, approval=current) != digest:
            raise ProductError(403, "DELETION_PROOF_INVALID", "监护关系、资料范围或处置审批已变更，请重新核验")
        if evidence.verified_at > now:
            raise ProductError(403, "DELETION_PROOF_INVALID", "再次核验回执的时间暂无法核对，请重试")
        expiry = min(evidence.expires_at, evidence.verified_at + ttl, session.expires_at, current.expires_at)
        connection.execute("DELETE FROM product_data_deletion_gateway_evidence WHERE expires_at<=?", (now.timestamp(),))
        inserted = connection.execute(
            "INSERT INTO product_data_deletion_gateway_evidence(evidence_digest,expires_at) VALUES (?,?) "
            "ON CONFLICT(evidence_digest) DO NOTHING",
            (secret_digest(str(evidence.evidence_ref)), evidence.expires_at.timestamp()),
        )
        if inserted.rowcount != 1:
            raise ProductError(403, "DELETION_PROOF_INVALID", "再次核验回执已使用")
        return issue_proof(connection, digest, expiry, now)


def consume(
    connection: sqlite3.Connection,
    reference: str,
    binding_digest: str,
    now: datetime,
) -> None:
    updated = connection.execute(
        "UPDATE product_data_deletion_proofs SET used_at=? WHERE digest=? AND binding_digest=? "
        "AND expires_at>? AND used_at IS NULL",
        (now.timestamp(), secret_digest(reference), binding_digest, now.timestamp()),
    )
    if updated.rowcount != 1:
        raise ProductError(403, "DELETION_PROOF_INVALID", "删除核验已失效或与当前会话及资料范围不符")
