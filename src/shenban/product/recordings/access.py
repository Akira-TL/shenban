from shenban.product.access import ProductAccess
from shenban.product.children.models import ConsentPurpose
from shenban.product.errors import ProductError
from shenban.product.grants.access import GrantAccess, GrantPermit
from shenban.product.identity.models import ActiveSession
from shenban.product.recordings.files import open_recording
from shenban.product.recordings.models import RecordingAuthorization, RecordingRecord, RecordingView
from shenban.product.recordings.repository import (
    initialize_recordings,
    load_recording,
    recording_connection,
    require_ready,
)


def bound_consents(record: RecordingRecord, permit: GrantPermit) -> None:
    if set(record.view.consent_ids) != {item.consent_id for item in permit.consent_bindings}:
        raise ProductError(403, "GRANT_DENIED", "录音原登记用途同意已不可用于本次访问")


class RecordingMediaAccess:
    def __init__(self, access: ProductAccess) -> None:
        self.settings, self.clock = access.settings, access.clock
        self.gate = GrantAccess(self.settings, self.clock)
        initialize_recordings(self.settings)

    def authorize(
        self, session: ActiveSession, recording_id: str, purpose: ConsentPurpose | None, org_id: str | None
    ) -> RecordingAuthorization:
        with recording_connection(self.settings) as connection:
            connection.execute("BEGIN")
            record = load_recording(connection, recording_id)
            requested = purpose if purpose is not None else record.view.purpose
            permit = self.gate.require(
                connection,
                session,
                record.resource(self.clock()),
                "audio.read",
                requested,
                org_id,
            )
            if requested != record.view.purpose:
                raise self.gate.denied()
            bound_consents(record, permit)
            require_ready(record, self.clock())
            return RecordingAuthorization(record, permit)

    def metadata(self, session: ActiveSession, recording_id: str, org_id: str | None) -> RecordingView:
        authorization = self.authorize(session, recording_id, None, org_id)
        audio = open_recording(self.settings, authorization.record)
        audio.close()
        return authorization.record.view

    def revalidate(self, snapshot: GrantPermit, session: ActiveSession | None = None) -> RecordingRecord:
        with recording_connection(self.settings) as connection:
            connection.execute("BEGIN")
            if session is not None:
                identity = self.gate.identities.current_identity(connection, session, self.clock())
                if (identity.user_id, identity.identity_provider, identity.identity_subject) != (
                    snapshot.actor_id,
                    snapshot.identity_provider,
                    snapshot.identity_subject,
                ):
                    raise self.gate.denied()
            record = load_recording(connection, snapshot.resource_id)
            current = self.gate.require_task(connection, snapshot, record.resource(self.clock()))
            if current.purpose != record.view.purpose:
                raise self.gate.denied()
            bound_consents(record, current)
            require_ready(record, self.clock())
            if session is not None:
                self.gate.identities.current_identity(connection, session, self.clock())
            return record
