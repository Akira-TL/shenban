from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.families.invitation_acceptance.models import FamilyInvitationAccepted
from shenban.product.families.invitation_acceptance.receipts import stored_operation
from shenban.product.families.invitation_acceptance.schema import initialize
from shenban.product.families.invitations.policy import validate_identity
from shenban.product.families.invitations.schema import read_record
from shenban.product.identity.models import ActiveSession
from shenban.product.invitations.dispatch import invitation_kind


class FamilyInvitationAcceptanceReads:
    def __init__(self, access: ProductAccess) -> None:
        self.settings, self.clock, self.identities = access.settings, access.clock, access.identities
        initialize(self.settings)

    def operation(self, session: ActiveSession, invitation_id: str, operation_id: str) -> FamilyInvitationAccepted:
        with connect(self.settings) as connection:
            connection.execute("BEGIN")
            now = self.clock()
            identity = self.identities.current_identity(connection, session, now)
            invitation_kind(connection, invitation_id)
            record = read_record(connection, invitation_id)
            validate_identity(identity, record.view.data_origin, self.settings, now)
            return stored_operation(connection, identity, record, operation_id)
