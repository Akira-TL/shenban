import sqlite3
from typing import Literal

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.families.invitation_acceptance.models import FamilyInvitationAccepted
from shenban.product.identity.models import ActiveSession
from shenban.product.organizations.invitations.accept import MemberInvitationAcceptor
from shenban.product.organizations.invitations.acceptance_reads import MemberInvitationAcceptanceReads
from shenban.product.organizations.invitations.models import AcceptInvitation, InvitationAccepted


def invitation_kind(connection: sqlite3.Connection, invitation_id: str) -> Literal["family", "organization"]:
    tables = {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN "
            "('product_family_invitations', 'product_member_invitations')"
        )
    }
    family = (
        "product_family_invitations" in tables
        and connection.execute(
            "SELECT 1 FROM product_family_invitations WHERE invitation_id = ?", (invitation_id,)
        ).fetchone()
        is not None
    )
    organization = (
        "product_member_invitations" in tables
        and connection.execute(
            "SELECT 1 FROM product_member_invitations WHERE invitation_id = ?", (invitation_id,)
        ).fetchone()
        is not None
    )
    if family and organization:
        raise ProductError(409, "STATE_TRANSITION_INVALID", "邀请标识存在冲突，请联系服务负责人核对")
    if not family and not organization:
        raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前可处理的邀请")
    return "family" if family else "organization"


def selected_kind(
    access: ProductAccess, session: ActiveSession, invitation_id: str
) -> Literal["family", "organization"]:
    with connect(access.settings) as connection:
        connection.execute("BEGIN")
        access.identities.current_identity(connection, session, access.clock())
        return invitation_kind(connection, invitation_id)


def accept_invitation(
    access: ProductAccess,
    member_acceptor: MemberInvitationAcceptor,
    session: ActiveSession,
    invitation_id: str,
    body: AcceptInvitation,
    key: str | None,
    request_id: str,
) -> InvitationAccepted | FamilyInvitationAccepted:
    if selected_kind(access, session, invitation_id) == "organization":
        return member_acceptor.accept(session, invitation_id, body, key, request_id)
    from shenban.product.families.invitation_acceptance.service import FamilyInvitationAcceptor

    return FamilyInvitationAcceptor(access).accept(session, invitation_id, body, key, request_id)


def read_acceptance_operation(
    access: ProductAccess,
    member_reads: MemberInvitationAcceptanceReads,
    session: ActiveSession,
    invitation_id: str,
    operation_id: str,
) -> InvitationAccepted | FamilyInvitationAccepted:
    if selected_kind(access, session, invitation_id) == "organization":
        return member_reads.operation(session, invitation_id, operation_id)
    from shenban.product.families.invitation_acceptance.reads import FamilyInvitationAcceptanceReads

    return FamilyInvitationAcceptanceReads(access).operation(session, invitation_id, operation_id)
