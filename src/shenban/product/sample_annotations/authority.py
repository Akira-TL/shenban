import sqlite3
from dataclasses import dataclass
from uuid import UUID

from shenban.product.access import ProductAccess
from shenban.product.deletion_requests.whole_child import require_open
from shenban.product.errors import ProductError
from shenban.product.grants.access import ChildResource, GrantPermit
from shenban.product.identity.models import ActiveSession, IdentityView, Role
from shenban.product.recordings.access import RecordingMediaAccess
from shenban.product.recordings.files import open_recording
from shenban.product.sample_annotations.models import MediaAccess, invalid
from shenban.product.sample_annotations.sources import CatalogScope, SampleRecord, missing, sample_record


@dataclass(frozen=True)
class SampleScope:
    org_id: UUID
    identity: IdentityView
    resource: ChildResource
    service_consent: str


class SampleAuthority:
    def __init__(self, access: ProductAccess, media: RecordingMediaAccess) -> None:
        self.access, self.media, self.grants = access, media, media.gate

    def scope(
        self,
        conn: sqlite3.Connection,
        session: ActiveSession,
        selected_org: str | None,
        child_id: UUID,
        resource_id: UUID,
    ) -> SampleScope:
        now = self.access.clock()
        identity = self.access.identities.current_identity(conn, session, now)
        if Role.CHILD in identity.roles:
            raise self.grants.denied()
        matches = tuple(
            member
            for member in identity.memberships
            if member.role == Role.THERAPIST
            and member.status == "active"
            and member.expires_at > now
            and "assessment.write" in member.actions
            and (selected_org is None or member.org_id == selected_org)
        )
        if not matches:
            raise self.grants.denied()
        if len(matches) != 1:
            raise invalid("X-Organization-ID", "请明确选择本次操作的机构")
        org_id = matches[0].org_id
        child = str(child_id)
        row = conn.execute("SELECT data_origin FROM product_children WHERE child_id=?", (child,)).fetchone()
        if row is None:
            raise missing()
        resource = ChildResource(str(resource_id), child, row[0], True)
        permit = self.grants.for_identity(
            conn, identity, resource, "assessment.write", "service", org_id, organization_only=True
        )
        require_open(conn, child)
        return SampleScope(UUID(org_id), identity, resource, consent_id(permit, "service"))

    def for_record(
        self, conn: sqlite3.Connection, session: ActiveSession, selected_org: str | None, sample_id: UUID
    ) -> tuple[SampleRecord, SampleScope]:
        sample = sample_record(conn, sample_id)
        if sample is None:
            raise missing()
        scope = self.scope(conn, session, selected_org, sample.summary.child_id, sample_id)
        if sample.source_org is not None and sample.source_org != scope.org_id:
            raise missing()
        expected = {scope.service_consent}
        if sample.purpose == "recognition_adaptation":
            permit = self.adaptation_permit(conn, scope)
            expected.add(consent_id(permit, "recognition_adaptation"))
        if set(sample.consent_ids) != expected:
            raise self.grants.denied()
        return sample, scope

    def adaptation_permit(self, conn: sqlite3.Connection, scope: SampleScope) -> GrantPermit:
        unavailable = None
        for action in ("progress.read", "audio.read"):
            try:
                permit = self.grants.for_identity(
                    conn,
                    scope.identity,
                    scope.resource,
                    action,
                    "recognition_adaptation",
                    str(scope.org_id),
                    organization_only=True,
                )
                if consent_id(permit, "service") == scope.service_consent:
                    return permit
            except ProductError as error:
                if error.status == 503:
                    unavailable = error
                elif error.status not in (403, 404):
                    raise
        raise unavailable or self.grants.denied()

    def catalog_scope(self, conn: sqlite3.Connection, scope: SampleScope, child_id: UUID) -> CatalogScope:
        try:
            adaptation = consent_id(self.adaptation_permit(conn, scope), "recognition_adaptation")
        except ProductError as error:
            if error.status not in (403, 404):
                raise
            adaptation = None
        return CatalogScope(
            child_id,
            scope.org_id,
            scope.identity.user_id,
            scope.resource.data_origin,
            scope.service_consent,
            adaptation,
        )

    def media_access(
        self, conn: sqlite3.Connection, session: ActiveSession, scope: SampleScope, sample: SampleRecord
    ) -> MediaAccess:
        if sample.retention_until <= self.access.clock():
            return MediaAccess(status="expired")
        record_id = str(sample.recording_id)
        resource = ChildResource(record_id, scope.resource.child_id, scope.resource.data_origin, True)
        try:
            self.grants.for_identity(
                conn, scope.identity, resource, "audio.read", sample.purpose, str(scope.org_id), organization_only=True
            )
            authorization = self.media.authorize_in(conn, session, record_id, sample.purpose, str(scope.org_id))
            recording = authorization.record.view
            if recording.recording_id != record_id or recording.revision != sample.recording_revision:
                return MediaAccess(status="unavailable")
            open_recording(self.access.settings, authorization.record).close()
        except ProductError as error:
            if error.status == 401:
                raise
            if error.status == 403:
                return MediaAccess(status="forbidden")
            if error.status == 404:
                return MediaAccess(status="missing")
            if error.status == 410:
                return MediaAccess(status="expired")
            return MediaAccess(status="unavailable")
        return MediaAccess(
            status="available",
            metadata_path=f"/api/v1/recordings/{record_id}",
            media_path=recording.media_path,
            duration_ms=recording.duration_ms,
        )


def consent_id(permit: GrantPermit, purpose: str) -> str:
    value = next((item.consent_id for item in permit.consent_bindings if item.purpose == purpose), None)
    if value is None:
        raise ProductError(403, "GRANT_DENIED", "资料的原用途同意已失效")
    return value
