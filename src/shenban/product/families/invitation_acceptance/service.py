import hashlib
import sqlite3

from shenban.product.access import ProductAccess
from shenban.product.children.onboarding.service import require_key
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.families.invitation_acceptance.commit import commit_acceptance
from shenban.product.families.invitation_acceptance.guards import (
    authorize,
    inviter_state,
    no_relationship,
    ready,
    recipient,
)
from shenban.product.families.invitation_acceptance.models import (
    AcceptanceSnapshot,
    AcceptanceSubmission,
    FamilyInvitationAccepted,
)
from shenban.product.families.invitation_acceptance.receipts import cached
from shenban.product.families.invitation_acceptance.schema import initialize
from shenban.product.families.invitations.evidence import FamilyInvitationEvidence
from shenban.product.families.invitations.ownership import signing_keys
from shenban.product.families.invitations.schema import read_record
from shenban.product.identity.models import ActiveSession
from shenban.product.invitations.dispatch import invitation_kind
from shenban.product.organizations.invitations.models import AcceptInvitation


class FamilyInvitationAcceptor:
    def __init__(self, access: ProductAccess) -> None:
        self.access = access
        self.verifier = FamilyInvitationEvidence(access.settings, access.clock)
        initialize(access.settings)

    def accept(
        self, session: ActiveSession, invitation_id: str, body: AcceptInvitation, key: str | None, request_id: str
    ) -> FamilyInvitationAccepted:
        try:
            return self.accept_bound(session, invitation_id, body, require_key(key), request_id)
        except sqlite3.IntegrityError:
            raise ProductError(409, "STATE_TRANSITION_INVALID", "邀请或监护关系已变化，请先核对当前结果") from None

    def accept_bound(
        self, session: ActiveSession, invitation_id: str, body: AcceptInvitation, key: str, request_id: str
    ) -> FamilyInvitationAccepted:
        access, authority = self.access, self.verifier.authority
        with connect(access.settings) as connection:
            connection.execute("BEGIN IMMEDIATE")
            now = access.clock()
            identity = access.identities.current_identity(connection, session, now)
            invitation_kind(connection, invitation_id)
            record = read_record(connection, invitation_id)
            recipient(access.settings, identity, record, body.token, now)
            keys = signing_keys(access.settings, record.view.data_origin)
            submission = AcceptanceSubmission(
                key=key,
                key_digest=hashlib.sha256(key.encode()).hexdigest(),
                request_digest=keys.request(invitation_id + "/" + body.model_dump_json(by_alias=True)),
                body=body,
            )
            recovered = cached(connection, identity, record, submission, now)
            if recovered is not None:
                return recovered
            ready(record, now)
            inviter, owner = inviter_state(connection, access.settings, access.identities, record, now)
            no_relationship(connection, identity, record.view.child_id)
        try:
            context = authority.context(inviter, owner)
            authorize(authority, inviter, record, owner, context)
            evidence = self.verifier.verify(
                inviter, identity, record.prepared.binding, record.prepared, body.identity_proof_ref
            )
            context = authority.context(inviter, owner)
            authorize(authority, inviter, record, owner, context)
        except ProductError:
            with connect(access.settings) as connection:
                connection.execute("BEGIN IMMEDIATE")
                now = access.clock()
                fresh = access.identities.current_identity(connection, session, now)
                invitation_kind(connection, invitation_id)
                latest = read_record(connection, invitation_id)
                recipient(access.settings, fresh, latest, body.token, now)
                recovered = cached(connection, fresh, latest, submission, now)
                if recovered is not None:
                    return recovered
            raise
        snapshot = AcceptanceSnapshot(record, identity, inviter, owner, context, evidence)
        return commit_acceptance(access, authority, session, snapshot, submission, request_id)
