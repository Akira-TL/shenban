import hashlib
import hmac
import secrets
import sqlite3
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from shenban.product.database import Clock, ProductSettings, connect, utc_now
from shenban.product.errors import ProductError
from shenban.product.identity.models import IdentityView, Role
from shenban.product.identity.store import IdentityStore
from shenban.product.invitations.keys import InvitationKeys
from shenban.product.organizations.invitations.gateway import MemberGateway
from shenban.product.organizations.invitations.inviter import assignment, inviter_state, ready
from shenban.product.organizations.invitations.models import (
    InvitationAcceptanceBinding,
    InvitationAcceptanceQuery,
    IssuedInvitationEvidence,
    StoredInvitationEvidence,
)
from shenban.product.organizations.invitations.policy import MemberInvitationAuthority, policy_digest
from shenban.product.organizations.invitations.schema import SCHEMA
from shenban.product.organizations.invitations.store import InvitationRecord, read_invitation


def proof_digest(reference: str) -> str:
    return hashlib.sha256(reference.encode()).hexdigest()


def binding(query: InvitationAcceptanceQuery) -> InvitationAcceptanceBinding:
    return InvitationAcceptanceBinding(
        identity_provider=query.identity_provider,
        identity_subject=query.identity_subject,
        invitation_id=query.invitation_id,
        org_id=query.org_id,
        invitation_revision=query.invitation_revision,
        invitee_identity_hash=query.invitee_identity_hash,
        recipient_ref=query.recipient_ref,
        policy_version=query.policy_version,
        policy_digest=query.policy_digest,
    )


def query_for(identity: IdentityView, record: InvitationRecord, reference: str) -> InvitationAcceptanceQuery:
    return InvitationAcceptanceQuery(
        identity_provider=identity.identity_provider,
        identity_subject=identity.identity_subject,
        invitation_id=UUID(record.view.invitation_id),
        org_id=UUID(record.view.target_id),
        invitation_revision=record.view.revision,
        invitee_identity_hash=record.view.invitee_identity_hash,
        recipient_ref=record.recipient_ref,
        policy_version=record.view.policy_version,
        policy_digest=record.policy_digest,
        identity_proof_ref=reference,
    )


def issue_synthetic_invitation_evidence(
    settings: ProductSettings, user_id: str, invitation_id: str, *, clock: Clock = utc_now
) -> IssuedInvitationEvidence:
    if not settings.allow_synthetic_data:
        raise ValueError("未明确启用虚构资料测试模式")
    identities = IdentityStore(settings)
    policies = MemberInvitationAuthority(settings, clock)
    with connect(settings) as connection:
        connection.executescript(SCHEMA)
        connection.execute("BEGIN IMMEDIATE")
        now = clock()
        record = read_invitation(connection, invitation_id)
        if record.view.data_origin != "synthetic":
            raise ProductError(403, "GRANT_DENIED", "本机证据不能用于真实来源邀请")
        ready(record, now)
        identity = identities.identity(connection, user_id, now=now)
        if identity.identity_provider != "local_research" or Role.CHILD in identity.roles:
            raise ProductError(403, "GRANT_DENIED", "本机邀请证据仅供有效的非儿童测试账号")
        keys = InvitationKeys(settings, data_origin="synthetic")
        if (
            record.recipient_ref != user_id
            or keys.recipient(record.view.target_id, f"local_research:{user_id}") != record.view.invitee_identity_hash
        ):
            raise ProductError(403, "GRANT_DENIED", "当前账号与邀请收件身份不匹配")
        inviter, member = inviter_state(connection, record, identities, now)
        context = policies.context(inviter, member, "synthetic")
        if (
            context.policy.policy_version != record.view.policy_version
            or policy_digest(context.policy) != record.policy_digest
        ):
            raise ProductError(409, "STATE_TRANSITION_INVALID", "邀请权限政策已有变化，请重新发起邀请")
        policies.authorize(context, assignment(record.view), now)
        reference = secrets.token_urlsafe(32)
        query = query_for(identity, record, reference)
        valid_until = min(record.view.expires_at, now + timedelta(minutes=30))
        evidence = StoredInvitationEvidence(
            **binding(query).model_dump(),
            proof_digest=proof_digest(reference),
            user_id=user_id,
            data_origin="synthetic",
            identity_matched=True,
            verification_ref=str(uuid4()),
            verified_at=now,
            valid_until=valid_until,
        )
        connection.execute(
            "INSERT INTO product_synthetic_invitation_evidence "
            "(proof_digest, user_id, invitation_id, evidence_json, valid_until) VALUES (?, ?, ?, ?, ?)",
            (
                evidence.proof_digest,
                user_id,
                invitation_id,
                evidence.model_dump_json(by_alias=True),
                valid_until.timestamp(),
            ),
        )
        return IssuedInvitationEvidence(
            invitation_id=invitation_id, user_id=user_id, identity_proof_ref=reference, valid_until=valid_until
        )


def verify_evidence(
    settings: ProductSettings,
    query: InvitationAcceptanceQuery,
    identity: IdentityView,
    record: InvitationRecord,
    clock: Clock,
) -> StoredInvitationEvidence:
    now = clock()
    if record.view.data_origin == "synthetic":
        if not settings.allow_synthetic_data or identity.identity_provider != "local_research":
            raise MemberGateway.denied()
        with connect(settings) as connection:
            connection.execute("BEGIN")
            row = connection.execute(
                "SELECT evidence_json, used_at FROM product_synthetic_invitation_evidence "
                "WHERE proof_digest = ? AND user_id = ? AND invitation_id = ?",
                (proof_digest(query.identity_proof_ref), identity.user_id, record.view.invitation_id),
            ).fetchone()
            if row is None or row[1] is not None:
                raise MemberGateway.denied()
            evidence = StoredInvitationEvidence.model_validate_json(row[0])
    else:
        if (
            identity.identity_provider == "local_research"
            or identity.verified_at is None
            or identity.verified_at.tzinfo is None
            or identity.verified_at.utcoffset() is None
            or identity.verified_at > now
        ):
            raise MemberGateway.denied()
        verified = MemberGateway(settings).verify(query)
        if not hmac.compare_digest(verified.identity_proof_ref.encode(), query.identity_proof_ref.encode()):
            raise MemberGateway.denied()
        evidence = StoredInvitationEvidence(
            **binding(verified).model_dump(),
            proof_digest=proof_digest(query.identity_proof_ref),
            user_id=identity.user_id,
            data_origin=verified.data_origin,
            identity_matched=verified.identity_matched,
            verification_ref=verified.verification_ref,
            verified_at=verified.verified_at,
            valid_until=verified.valid_until,
        )
    expected = binding(query)
    actual = InvitationAcceptanceBinding(
        identity_provider=evidence.identity_provider,
        identity_subject=evidence.identity_subject,
        invitation_id=evidence.invitation_id,
        org_id=evidence.org_id,
        invitation_revision=evidence.invitation_revision,
        invitee_identity_hash=evidence.invitee_identity_hash,
        recipient_ref=evidence.recipient_ref,
        policy_version=evidence.policy_version,
        policy_digest=evidence.policy_digest,
    )
    if (
        actual != expected
        or evidence.proof_digest != proof_digest(query.identity_proof_ref)
        or evidence.user_id != identity.user_id
        or evidence.data_origin != record.view.data_origin
        or not evidence.identity_matched
        or not evidence.verified_at <= now < evidence.valid_until
    ):
        raise MemberGateway.denied()
    return evidence


def consume_evidence(connection: sqlite3.Connection, evidence: StoredInvitationEvidence, now: datetime) -> None:
    if not evidence.verified_at <= now < evidence.valid_until:
        raise MemberGateway.denied()
    if evidence.data_origin == "synthetic":
        changed = connection.execute(
            "UPDATE product_synthetic_invitation_evidence SET used_at = ?, used_invitation_id = ? "
            "WHERE proof_digest = ? AND user_id = ? AND invitation_id = ? AND used_at IS NULL AND valid_until > ?",
            (
                now.timestamp(),
                str(evidence.invitation_id),
                evidence.proof_digest,
                evidence.user_id,
                str(evidence.invitation_id),
                now.timestamp(),
            ),
        )
        if changed.rowcount != 1:
            raise MemberGateway.denied()
    connection.execute(
        "INSERT INTO product_invitation_acceptance_evidence VALUES (?, ?, ?, ?, ?)",
        (
            str(evidence.invitation_id),
            evidence.user_id,
            evidence.proof_digest,
            evidence.model_dump_json(by_alias=True),
            now.timestamp(),
        ),
    )
