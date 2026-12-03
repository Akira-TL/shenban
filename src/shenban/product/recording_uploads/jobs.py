from datetime import UTC, datetime

from shenban.product.access import ProductAccess
from shenban.product.consents.models import ConsentImpactJob
from shenban.product.consents.service import ConsentService
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.recording_uploads import assessment
from shenban.product.recording_uploads.authority import denied, request_binding
from shenban.product.recording_uploads.deletion import deletion_view
from shenban.product.recording_uploads.models import JobInput, RecordingDeletionJob, RecordingJob, UploadBinding
from shenban.product.recording_uploads.schema import transaction


def read_job(
    access: ProductAccess, service: ConsentService, session: ActiveSession, identifier: str
) -> ConsentImpactJob | RecordingJob | RecordingDeletionJob:
    with transaction(access.settings) as connection:
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='recording_processing_jobs'"
        ).fetchone()
        if exists:
            removed = connection.execute(
                "SELECT * FROM recording_deletion_jobs WHERE job_id=?", (identifier,)
            ).fetchone()
            replayed = connection.execute(
                "SELECT *, 'succeeded' AS status, NULL AS error_code, 2 AS revision "
                "FROM recording_replayed_deletions WHERE job_id=?",
                (identifier,),
            ).fetchone()
            row = connection.execute(
                "SELECT j.*,u.actor_id,u.child_id,u.binding_json FROM recording_processing_jobs j "
                "JOIN recording_uploads u USING(upload_id) WHERE job_id=?",
                (identifier,),
            ).fetchone()
            impact = connection.execute("SELECT 1 FROM product_consent_jobs WHERE job_id=?", (identifier,)).fetchone()
            if sum(value is not None for value in (removed, replayed, row, impact)) > 1:
                raise ProductError(409, "STATE_TRANSITION_INVALID", "任务标识冲突，请联系服务负责人")
            if removed is not None:
                return deletion_view(connection, access, session, removed)
            if replayed is not None:
                return deletion_view(connection, access, session, replayed, replayed_before_publication=True)
            if row is not None:
                if row["actor_id"] != session.identity.user_id:
                    raise ProductError(404, "RESOURCE_NOT_FOUND", "没有当前账号可读取的录音任务")
                original = UploadBinding.model_validate_json(row["binding_json"])
                if original.assessment is not None:
                    assessment.require_upload(connection, access, session, original, require_session=False)
                else:
                    current = request_binding(connection, access, session, row["child_id"], original.purpose)
                    if current.model_copy(update={"session_id": original.session_id}) != original:
                        raise denied()
                return RecordingJob(
                    job_id=identifier,
                    child_id=row["child_id"],
                    input_snapshot=JobInput(upload_id=row["upload_id"], purpose=original.purpose),
                    status=row["status"],
                    result_ref=row["recording_id"] if row["status"] == "succeeded" else None,
                    error_code=row["error_code"],
                    revision=row["revision"],
                    created_by=row["actor_id"],
                    created_at=datetime.fromtimestamp(row["created_at"], UTC),
                    updated_at=datetime.fromtimestamp(row["updated_at"], UTC),
                    data_origin=original.data_origin,
                )
    return service.impact_job(session, identifier)
