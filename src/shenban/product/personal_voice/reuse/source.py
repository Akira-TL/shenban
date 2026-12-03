import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import Final
from uuid import UUID

from shenban.product.children.models import ConsentPurpose
from shenban.product.collections import repository as collections
from shenban.product.collections.authority import CollectionScope
from shenban.product.collections.models import CollectionView
from shenban.product.collections.plans.models import PublishedPlanItem
from shenban.product.collections.samples.authority import attached_source
from shenban.product.collections.samples.links import active_samples
from shenban.product.collections.samples.repository import sample_row
from shenban.product.collections.samples.service import Samples
from shenban.product.errors import ProductError
from shenban.product.grants.consents import bind_consents, current_consents
from shenban.product.grants.models import DataOrigin, PurposeConsent
from shenban.product.identity.models import ActiveSession, IdentityView, Role
from shenban.product.personal_voice.reuse.models import ReuseReadAuthority, ReusedSample
from shenban.product.recording_uploads.authority import request_binding, verify_worker
from shenban.product.recording_uploads.models import UploadBinding
from shenban.product.recordings.access import RecordingMediaAccess, bound_consents
from shenban.product.recordings.files import open_recording
from shenban.product.recordings.models import RecordingRecord

ORIGINAL_PURPOSE: Final = "recognition_adaptation"


def unavailable_source() -> ProductError:
    return ProductError(404, "RESOURCE_NOT_FOUND", "这份识别录音或原用途授权当前不可用。")


def _upload_scope(
    binding: UploadBinding,
) -> tuple[str, str, str, DataOrigin, str, int, int, tuple[PurposeConsent, ...]]:
    return (
        binding.child_id,
        binding.family_id,
        binding.guardian_id,
        binding.data_origin,
        binding.relationship_id,
        binding.relationship_revision,
        binding.service_revision,
        binding.consent_bindings,
    )


@dataclass(frozen=True)
class Original:
    sample_id: UUID
    revision: int
    collection: CollectionView
    recording: RecordingRecord
    upload: UploadBinding
    item_id: UUID


class OriginalRecordings:
    def __init__(self, samples: Samples) -> None:
        self.samples = samples
        self.access = samples.access
        self.media = RecordingMediaAccess(self.access)

    def validated(
        self,
        connection: sqlite3.Connection,
        scope: CollectionScope,
        identifier: UUID,
        revision: int,
        now: datetime,
    ) -> Original:
        workspace = scope.workspace
        activity = workspace.activity
        row = sample_row(connection, identifier)
        if (
            row is None
            or row["revision"] != revision
            or row["child_id"] != activity.child_id
            or row["purpose"] != ORIGINAL_PURPOSE
        ):
            raise unavailable_source()
        batch = collections.find(connection, scope, now, identifier=UUID(row["collection_id"]))
        item = UUID(row["item_id"])
        if (
            batch is None
            or batch.kind != "recognition"
            or batch.status != "draft"
            or active_samples(connection, batch.collection_id, now).get(item) != identifier
        ):
            raise unavailable_source()
        upload = UploadBinding.model_validate_json(row["authority_json"])
        purposes: tuple[ConsentPurpose, ...] = ("service", ORIGINAL_PURPOSE, "voice_synthesis")
        consents = current_consents(
            connection, activity.primary_guardian_id, activity.child_id, activity.data_origin, now
        )
        effective = bind_consents(consents, purposes, workspace.consent_id)
        if effective != bind_consents(scope.consents, purposes, workspace.consent_id):
            raise unavailable_source()
        recognition = tuple(item for item in effective if item.purpose != "voice_synthesis")
        if upload.purpose != ORIGINAL_PURPOSE or _upload_scope(upload) != (
            activity.child_id,
            activity.family_id,
            activity.primary_guardian_id,
            activity.data_origin,
            workspace.relationship_id,
            workspace.relationship_revision,
            workspace.consent_revision,
            recognition,
        ):
            raise unavailable_source()
        recording = attached_source(
            connection,
            upload,
            UUID(row["recording_id"]),
            now,
            revision=row["recording_revision"],
        )
        if (
            recording.view.purpose != ORIGINAL_PURPOSE
            or recording.assessment_id is not None
            or str(batch.consent_id) not in recording.view.consent_ids
        ):
            raise unavailable_source()
        return Original(identifier, revision, batch, recording, upload, item)

    def plan_item(
        self,
        connection: sqlite3.Connection,
        scope: CollectionScope,
        identity: IdentityView,
        source: Original,
    ) -> PublishedPlanItem:
        plan = self.samples.plans.require_for_identity(
            identity,
            source.collection.collection_plan_version_id,
            "recognition",
            scope.workspace.activity.data_origin,
            scope.age_years,
            connection=connection,
        )
        item = next((item for item in plan.items if item.item_id == source.item_id), None)
        if item is None:
            raise unavailable_source()
        return item

    @staticmethod
    def matches(original_item: PublishedPlanItem, target_item: PublishedPlanItem) -> bool:
        return (original_item.content_version_id, original_item.category) == (
            target_item.content_version_id,
            target_item.category,
        )

    def reader(
        self,
        connection: sqlite3.Connection,
        session: ActiveSession,
        source: Original,
        reuse_id: UUID,
    ) -> ReuseReadAuthority:
        recording = source.recording.view
        permission = self.media.authorize_in(connection, session, recording.recording_id, ORIGINAL_PURPOSE, None)
        if permission.record != source.recording:
            raise unavailable_source()
        recognition = request_binding(connection, self.access, session, recording.child_id, ORIGINAL_PURPOSE)
        if (
            _upload_scope(recognition) != _upload_scope(source.upload)
            or permission.permit.consent_bindings != recognition.consent_bindings
        ):
            raise unavailable_source()
        return ReuseReadAuthority(reuse_id=reuse_id, recognition=recognition, permit=permission.permit)

    def verified_reader(
        self,
        connection: sqlite3.Connection,
        source: Original,
        reader: ReuseReadAuthority,
        now: datetime,
    ) -> None:
        authority = verify_worker(connection, self.access, reader.recognition)
        activity = authority.activity
        permit, record = reader.permit, source.recording
        if (
            reader.recognition.purpose != ORIGINAL_PURPOSE
            or _upload_scope(reader.recognition) != _upload_scope(source.upload)
            or permit.purpose != ORIGINAL_PURPOSE
            or permit.scope != "audio.read"
            or permit.org_id is not None
            or permit.resource_id != record.view.recording_id
            or not permit.child_id == record.view.child_id == activity.child_id
            or not permit.data_origin == record.view.data_origin == activity.data_origin
            or permit.relationship_id != authority.relationship_id
            or permit.relationship_revision != authority.relationship_revision
            or (permit.actor_id, permit.identity_provider, permit.identity_subject)
            != (
                reader.recognition.actor_id,
                reader.recognition.provider,
                reader.recognition.subject,
            )
            or permit.consent_bindings != reader.recognition.consent_bindings
        ):
            raise unavailable_source()
        identity = self.access.identities.identity(connection, activity.actor_id, now=now)
        if Role.CHILD in identity.roles:
            original_for_session = source.upload.model_copy(update={"session_id": reader.recognition.session_id})
            if original_for_session != reader.recognition:
                raise unavailable_source()
        else:
            self.media.gate.require_task(connection, permit, record.resource(now))
        bound_consents(record, permit)
        open_recording(self.access.settings, record).close()

    @staticmethod
    def matches_snapshot(saved: ReusedSample, source: Original) -> bool:
        return (
            saved.source_sample_id == source.sample_id
            and saved.source_revision == source.revision
            and saved.original_collection_id == source.collection.collection_id
            and saved.recognition_consent_id == source.collection.consent_id
            and str(saved.recording_id) == source.recording.view.recording_id
            and saved.recording_revision == source.recording.view.revision
        )
