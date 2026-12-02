import json
import secrets
import sqlite3
from datetime import datetime, timedelta

from shenban.product.access import ProductAccess
from shenban.product.deletion_requests.models import PreviewRequest, ResourceType, VerifiedDeletion, VerifyDeletion
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.expression_sessions.repository import transaction
from shenban.product.grants.ownership import GrantOwner, require_owner
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import consume_credential, secret_digest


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


def binding(connection: sqlite3.Connection, owner: GrantOwner, session: ActiveSession, scope: PreviewRequest) -> str:
    targets = connection.execute(
        "SELECT r.record_id,r.session_id, "
        "(SELECT max(revision) FROM product_expression_record_versions WHERE record_id=r.record_id),"
        "(SELECT max(revision) FROM product_expression_session_versions WHERE session_id=r.session_id) "
        "FROM product_expression_records r JOIN product_expression_sessions s USING(session_id) "
        "WHERE r.child_id=? AND s.child_id=? ORDER BY r.record_id",
        (str(scope.child_id), str(scope.child_id)),
    ).fetchall()
    value = ProofBinding(
        provider=owner.identity.identity_provider,
        subject=owner.identity.identity_subject,
        actor_id=owner.identity.user_id,
        session_id=session.session_id,
        relationship_id=owner.relationship_id,
        relationship_revision=owner.relationship_revision,
        data_origin=owner.data_origin,
        scope=scope,
        targets_digest=secret_digest(json.dumps(targets)),
    )
    return secret_digest(value.model_dump_json())


def available_types(access: ProductAccess, owner: GrantOwner) -> tuple[ResourceType, ...]:
    if (
        access.settings.allow_synthetic_data
        and owner.data_origin == "synthetic"
        and owner.identity.identity_provider == "local_research"
    ):
        return ("expression_records",)
    return ()


def verify_scope(access: ProductAccess, owner: GrantOwner, scope: PreviewRequest) -> None:
    supported = available_types(access, owner)
    if not supported:
        raise ProductError(503, "SERVICE_UNAVAILABLE", "正式删除核验及处置策略尚未接入")
    if any(resource not in supported for resource in scope.resource_types):
        raise ProductError(409, "DELETION_SCOPE_UNAVAILABLE", "所选资料的实际处置流程尚未就绪")


def scope_for(request: PreviewRequest) -> PreviewRequest:
    return PreviewRequest(child_id=request.child_id, resource_types=tuple(sorted(request.resource_types)))


def verify(access: ProductAccess, session: ActiveSession, request: VerifyDeletion) -> VerifiedDeletion:
    scope = scope_for(request)
    reference = secrets.token_urlsafe(32)
    with transaction(access.settings, write=True) as connection:
        now = access.clock()
        owner = require_owner(
            connection, access.settings, access.identities, session, str(scope.child_id), now, include_archived=True
        )
        verify_scope(access, owner, scope)
        if consume_credential(connection, request.credential, now, user_id=owner.identity.user_id) is None:
            raise ProductError(403, "DELETION_PROOF_INVALID", "再次核验凭证无效、已使用或已过期")
        expiry = min(session.expires_at, now + timedelta(seconds=access.settings.credential_ttl_seconds))
        connection.execute("DELETE FROM product_data_deletion_proofs WHERE expires_at<=?", (now.timestamp(),))
        connection.execute(
            "INSERT INTO product_data_deletion_proofs VALUES (?,?,?,NULL)",
            (secret_digest(reference), binding(connection, owner, session, scope), expiry.timestamp()),
        )
    return VerifiedDeletion(guardian_proof_ref=reference, valid_until=expiry)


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
