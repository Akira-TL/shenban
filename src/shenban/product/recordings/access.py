import sqlite3

from shenban.product.access import ProductAccess
from shenban.product.children.models import ConsentPurpose
from shenban.product.errors import ProductError
from shenban.product.grants.access import GrantPermit
from shenban.product.identity.models import ActiveSession, Role
from shenban.product.recordings.files import open_recording
from shenban.product.recordings.models import RecordingAuthorization, RecordingRecord, RecordingView
from shenban.product.recordings.repository import (
    initialize_recordings,
    load_recording,
    published_upload,
    recording_connection,
    require_ready,
)


def bound_consents(record: RecordingRecord, permit: GrantPermit) -> None:
    if set(record.view.consent_ids) != {item.consent_id for item in permit.consent_bindings}:
        raise ProductError(403, "GRANT_DENIED", "录音原登记用途同意已不可用于本次访问")


class RecordingMediaAccess:
    def __init__(self, access: ProductAccess) -> None:
        from shenban.product.assessments.authority import AssessmentAuthority

        self.access = access
        self.settings, self.clock = access.settings, access.clock
        self.assessment_authority = AssessmentAuthority(access)
        self.gate = self.assessment_authority.grants
        initialize_recordings(self.settings)

    def child_permit(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        record: RecordingRecord,
        purpose: ConsentPurpose,
        org_id: str | None,
    ) -> GrantPermit:
        from shenban.product.recording_uploads.authority import request_binding
        from shenban.product.recording_uploads.models import UploadBinding

        if (
            org_id is not None
            or record.view.fixture_provenance is not None
            or record.view.created_by != session.identity.user_id
            or purpose != record.view.purpose
        ):
            raise self.gate.denied()
        scope = request_binding(connection, self.access, session, record.view.child_id, purpose)
        if scope.actor_id == scope.guardian_id or record.view.data_origin != scope.data_origin:
            raise self.gate.denied()
        row = connection.execute(
            "SELECT u.binding_json FROM recording_uploads u JOIN recording_processing_jobs j USING(upload_id) "
            "WHERE j.recording_id=? AND u.actor_id=?",
            (record.view.recording_id, scope.actor_id),
        ).fetchone()
        if row is None:
            raise self.gate.denied()
        original = UploadBinding.model_validate_json(row[0])
        if scope.model_copy(update={"session_id": original.session_id}) != original:
            raise self.gate.denied()
        return GrantPermit(
            actor_id=scope.actor_id,
            identity_provider=scope.provider,
            identity_subject=scope.subject,
            resource_id=record.view.recording_id,
            child_id=scope.child_id,
            data_origin=scope.data_origin,
            scope="audio.read",
            purpose=scope.purpose,
            org_id=None,
            membership_id=None,
            membership_revision=None,
            relationship_id=scope.relationship_id,
            relationship_revision=scope.relationship_revision,
            grant_id=None,
            grant_version=None,
            consent_bindings=scope.consent_bindings,
        )

    def upload_source(self, connection: sqlite3.Connection, record: RecordingRecord) -> None:
        if record.assessment_id is not None:
            raise self.gate.denied()
        published_upload(connection, record)

    def authorize(
        self, session: ActiveSession, recording_id: str, purpose: ConsentPurpose | None, org_id: str | None
    ) -> RecordingAuthorization:
        with recording_connection(self.settings) as connection:
            connection.execute("BEGIN")
            return self.authorize_in(connection, session, recording_id, purpose, org_id)

    def authorize_in(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        recording_id: str,
        purpose: ConsentPurpose | None,
        org_id: str | None,
    ) -> RecordingAuthorization:
        record = load_recording(connection, recording_id)
        requested = purpose if purpose is not None else record.view.purpose
        source = published_upload(connection, record)
        if record.assessment_id is not None:
            from shenban.product.recording_uploads.assessment import audio_permit

            permit = audio_permit(connection, self.assessment_authority, session, record, source, org_id)
        elif Role.CHILD in session.identity.roles:
            permit = self.child_permit(connection, session, record, requested, org_id)
        else:
            permit = self.gate.require(
                connection, session, record.resource(self.clock()), "audio.read", requested, org_id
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
            source = published_upload(connection, record)
            if record.assessment_id is not None:
                from shenban.product.recording_uploads.assessment import audio_permit

                if session is None:
                    raise self.gate.denied()
                current = audio_permit(connection, self.assessment_authority, session, record, source, snapshot.org_id)
                if current != snapshot:
                    raise self.gate.denied()
            elif session is not None and Role.CHILD in session.identity.roles:
                current = self.child_permit(connection, session, record, snapshot.purpose, snapshot.org_id)
                if current != snapshot:
                    raise self.gate.denied()
            else:
                current = self.gate.require_task(connection, snapshot, record.resource(self.clock()))
            if current.purpose != record.view.purpose:
                raise self.gate.denied()
            bound_consents(record, current)
            require_ready(record, self.clock())
            if session is not None:
                self.gate.identities.current_identity(connection, session, self.clock())
            return record
