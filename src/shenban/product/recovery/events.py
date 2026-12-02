import sqlite3
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime

from shenban.product.deletion_requests.models import ImpactSummary, PreviewRequest
from shenban.product.expression_sessions.models import FrozenModel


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


def ids(connection: sqlite3.Connection, table: str, key: str, job_id: str) -> tuple[UUID, ...]:
    return tuple(
        UUID(row[0])
        for row in connection.execute(f"SELECT {key} FROM {table} WHERE job_id=? ORDER BY {key}", (job_id,))
    )


def capture(connection: sqlite3.Connection, job_id: str, export_ids: tuple[UUID, ...]) -> AcceptedErasure:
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
    return AcceptedErasure(
        job_id=UUID(job_id),
        owner=AcceptedOwner(
            actor_id=job["actor_id"],
            family_id=job["owner_family_id"],
            relationship_id=job["relationship_id"],
            relationship_revision=job["relationship_revision"],
        ),
        scope=PreviewRequest.model_validate_json(job["scope_json"]),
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
        ),
        operation_id=job["operation_id"],
        request_digest=job["request_digest"],
        created_at=datetime.fromtimestamp(job["created_at"], UTC),
    )
