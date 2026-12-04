import sqlite3
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, RootModel

from shenban.product.children.models import ConsentPurpose
from shenban.product.deletion_requests.models import (
    DeviceBindingErasureTarget,
    DevicePairingErasureTarget,
    ImpactSummary,
    PreviewRequest,
)
from shenban.product.expression_sessions.models import FrozenModel
from shenban.product.grants.models import DataOrigin, GrantConfiguration, SubjectType


class AcceptedOwner(FrozenModel):
    actor_id: UUID
    family_id: UUID
    relationship_id: UUID
    relationship_revision: int


class ExpressionTarget(FrozenModel):
    session_id: UUID
    record_id: UUID | None


class AvatarTarget(FrozenModel):
    asset_id: UUID
    byte_size: int


class ErasureTargets(FrozenModel):
    expressions: tuple[ExpressionTarget, ...]
    recordings: tuple[UUID, ...]
    uploads: tuple[UUID, ...]
    samples: tuple[UUID, ...]
    adaptations: tuple[UUID, ...]
    avatars: tuple[AvatarTarget, ...]
    exports: tuple[UUID, ...] = ()
    device_bindings: tuple[DeviceBindingErasureTarget, ...] | None = None
    device_pairings: tuple[DevicePairingErasureTarget, ...] | None = None


class AcceptedErasure(FrozenModel):
    kind: Literal["request"] = "request"
    job_id: UUID
    owner: AcceptedOwner
    scope: PreviewRequest
    impact: ImpactSummary
    targets: ErasureTargets
    operation_id: UUID
    request_digest: str
    created_at: AwareDatetime


class ExpressionRecordErasure(FrozenModel):
    kind: Literal["expression_record"] = "expression_record"
    job_id: UUID
    child_id: UUID
    owner: AcceptedOwner
    record_id: UUID
    session_id: UUID
    consent_id: UUID
    consent_revision: int
    expected_revision: int
    operation_id: UUID
    request_digest: str
    created_at: AwareDatetime


class RecordingTarget(FrozenModel):
    action: Literal["recording_deletion"] = "recording_deletion"
    recording_id: UUID
    purpose: ConsentPurpose
    consent_ids: tuple[UUID, ...]
    recording_revision: int


class RecordingUploadTarget(FrozenModel):
    upload_id: UUID
    processing_id: UUID


class RecordingErasure(FrozenModel):
    kind: Literal["recording"] = "recording"
    job_id: UUID
    child_id: UUID
    owner: AcceptedOwner
    target: RecordingTarget
    upload: RecordingUploadTarget | None
    operation_key: str
    request_digest: str
    created_at: AwareDatetime


class ConsentWithdrawal(FrozenModel):
    kind: Literal["consent_withdrawal"] = "consent_withdrawal"
    job_id: UUID
    consent_id: UUID
    guardian_id: UUID
    child_id: UUID
    family_id: UUID
    purpose: ConsentPurpose
    data_origin: Literal["real", "synthetic"]
    policy_version: str
    consent_revision: Annotated[int, Field(ge=2)]
    current_revision_before: Annotated[int, Field(ge=1)] | None = None
    granted_at: AwareDatetime
    consent_created_at: AwareDatetime
    revoked_at: AwareDatetime


class VoiceDisabled(FrozenModel):
    kind: Literal["voice_disabled"] = "voice_disabled"
    job_id: UUID
    child_id: UUID
    family_id: UUID
    data_origin: Literal["real", "synthetic"]
    voice_id: UUID
    version_id: UUID
    revision: Annotated[int, Field(ge=2)]
    disabled_at: AwareDatetime


class GrantTarget(FrozenModel):
    job_id: UUID
    grant_id: UUID
    child_id: UUID
    family_id: UUID
    guardian_id: UUID
    relationship_id: UUID
    data_origin: DataOrigin
    subject_type: SubjectType
    subject_id: UUID
    revision: Annotated[int, Field(ge=2)]
    grant_version: Annotated[int, Field(ge=2)]
    grant_created_at: AwareDatetime


class GrantRevocation(GrantTarget):
    kind: Literal["grant_revocation"] = "grant_revocation"
    revoked_at: AwareDatetime


class GrantRestriction(GrantTarget):
    kind: Literal["grant_restriction"] = "grant_restriction"
    operation_id: UUID
    authorization: GrantConfiguration | None
    restricted_at: AwareDatetime


ErasureEntry = (
    AcceptedErasure
    | ExpressionRecordErasure
    | RecordingErasure
    | ConsentWithdrawal
    | VoiceDisabled
    | GrantRevocation
    | GrantRestriction
)


class LedgerEntry(RootModel[Annotated[ErasureEntry, Field(discriminator="kind")]]):
    pass


def ids(connection: sqlite3.Connection, table: str, key: str, job_id: str) -> tuple[UUID, ...]:
    return tuple(
        UUID(row[0])
        for row in connection.execute(f"SELECT {key} FROM {table} WHERE job_id=? ORDER BY {key}", (job_id,))
    )


def capture(connection: sqlite3.Connection, job_id: str, export_ids: tuple[UUID, ...]) -> AcceptedErasure:
    from shenban.product.devices.erasure_pairings import registered_pairings
    from shenban.product.devices.media.erasure_bindings import registered_targets

    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    job = cursor.execute(
        "SELECT j.*,c.owner_family_id FROM product_data_deletion_jobs j "
        "JOIN product_children c USING(child_id) WHERE j.job_id=?",
        (job_id,),
    ).fetchone()
    if job is None:
        raise ValueError("无法绑定已受理的删除范围")
    expressions = connection.execute(
        "SELECT session_id,record_id FROM product_data_deletion_expressions WHERE job_id=? ORDER BY session_id",
        (job_id,),
    )
    avatars = connection.execute(
        "SELECT asset_id,byte_size FROM product_data_deletion_avatars WHERE job_id=? ORDER BY asset_id", (job_id,)
    )
    uploads = connection.execute(
        "SELECT upload_id FROM product_data_deletion_uploads WHERE job_id=? UNION "
        "SELECT p.upload_id FROM recording_processing_jobs p JOIN product_data_deletion_recordings r "
        "USING(recording_id) WHERE r.job_id=? ORDER BY upload_id",
        (job_id, job_id),
    )
    scope = PreviewRequest.model_validate_json(job["scope_json"])
    return AcceptedErasure(
        job_id=UUID(job_id),
        owner=AcceptedOwner(
            actor_id=job["actor_id"],
            family_id=job["owner_family_id"],
            relationship_id=job["relationship_id"],
            relationship_revision=job["relationship_revision"],
        ),
        scope=scope,
        impact=ImpactSummary.model_validate_json(job["impact_json"]),
        targets=ErasureTargets(
            expressions=tuple(
                ExpressionTarget(session_id=session, record_id=record) for session, record in expressions
            ),
            recordings=ids(connection, "product_data_deletion_recordings", "recording_id", job_id),
            uploads=tuple(UUID(upload_id) for (upload_id,) in uploads),
            samples=ids(connection, "product_data_deletion_samples", "sample_id", job_id),
            adaptations=ids(connection, "product_data_deletion_adaptations", "adaptation_id", job_id),
            avatars=tuple(AvatarTarget(asset_id=asset, byte_size=size) for asset, size in avatars),
            exports=export_ids,
            device_bindings=registered_targets(connection, job_id) if scope.whole_child else None,
            device_pairings=registered_pairings(connection, job_id) if scope.whole_child else None,
        ),
        operation_id=job["operation_id"],
        request_digest=job["request_digest"],
        created_at=datetime.fromtimestamp(job["created_at"], UTC),
    )


def capture_record(connection: sqlite3.Connection, job_id: str) -> ExpressionRecordErasure:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute(
        "SELECT d.*,c.owner_family_id FROM product_expression_record_deletions d "
        "JOIN product_children c USING(child_id) WHERE d.job_id=?",
        (job_id,),
    ).fetchone()
    if row is None:
        raise ValueError("无法绑定单条表达删除")
    return ExpressionRecordErasure(
        job_id=UUID(job_id),
        child_id=row["child_id"],
        owner=AcceptedOwner(
            actor_id=row["actor_id"],
            family_id=row["owner_family_id"],
            relationship_id=row["relationship_id"],
            relationship_revision=row["relationship_revision"],
        ),
        record_id=row["record_id"],
        session_id=row["session_id"],
        consent_id=row["consent_id"],
        consent_revision=row["consent_revision"],
        expected_revision=row["expected_revision"],
        operation_id=row["operation_id"],
        request_digest=row["request_digest"],
        created_at=datetime.fromtimestamp(row["created_at"], UTC),
    )


def capture_recording(connection: sqlite3.Connection, job_id: str) -> RecordingErasure:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute(
        "SELECT d.*,c.owner_family_id,p.upload_id,p.job_id AS processing_id FROM recording_deletion_jobs d "
        "JOIN product_children c USING(child_id) LEFT JOIN recording_processing_jobs p USING(recording_id) "
        "WHERE d.job_id=?",
        (job_id,),
    ).fetchone()
    if row is None:
        raise ValueError("无法绑定单条录音删除")
    target = RecordingTarget.model_validate_json(row["input_json"])
    if str(target.recording_id) != row["recording_id"]:
        raise ValueError("录音删除回执与录音标识不一致")
    return RecordingErasure(
        job_id=UUID(job_id),
        child_id=row["child_id"],
        owner=AcceptedOwner(
            actor_id=row["actor_id"],
            family_id=row["owner_family_id"],
            relationship_id=row["owner_relationship_id"],
            relationship_revision=row["owner_revision"],
        ),
        target=target,
        upload=(
            RecordingUploadTarget(upload_id=row["upload_id"], processing_id=row["processing_id"])
            if row["upload_id"] is not None
            else None
        ),
        operation_key=row["operation_key"],
        request_digest=row["request_digest"],
        created_at=datetime.fromtimestamp(row["created_at"], UTC),
    )
