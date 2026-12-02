from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.collections.samples.models import QualityJob
from shenban.product.collections.samples.service import Samples
from shenban.product.consents.issuance.models import ConsentPolicySnapshot
from shenban.product.consents.issuance.routes import mount_consent_issuance
from shenban.product.consents.models import ConsentImpactJob, RevokeConsent, RevokedConsent
from shenban.product.consents.service import ConsentService
from shenban.product.expression_records.deletion import ExpressionRecordRemovals, RecordRemovalJob
from shenban.product.expression_sessions.recognition.models import RecognitionJob
from shenban.product.expression_sessions.recognition.service import ExpressionRecognition
from shenban.product.recording_uploads.jobs import read_job
from shenban.product.recording_uploads.models import RecordingDeletionJob, RecordingJob
from shenban.product.responses import ApiReply, response_meta


def mount_consents(
    router: APIRouter,
    access: ProductAccess,
    recognition: ExpressionRecognition,
    record_removals: ExpressionRecordRemovals,
    samples: Samples,
) -> None:
    service = ConsentService(access.settings, access.clock)
    mount_consent_issuance(router, access)

    @router.post("/consents/{consent_id}/revoke")
    def revoke_consent(
        consent_id: UUID,
        body: RevokeConsent,
        request: Request,
        response: Response,
        idempotency_key: Annotated[str | None, Header()] = None,
    ) -> ApiReply[RevokedConsent]:
        session = access.write(request)
        meta = response_meta(response, access.clock)
        value = service.revoke(session, str(consent_id), body, idempotency_key, meta.request_id)
        meta.revision = value.revision
        meta.server_time = access.clock()
        return ApiReply(data=value, meta=meta)

    @router.get("/jobs/{job_id}")
    def impact_job(
        job_id: UUID, request: Request, response: Response
    ) -> ApiReply[
        ConsentImpactJob | RecordingJob | RecordingDeletionJob | RecognitionJob | RecordRemovalJob | QualityJob
    ]:
        session = access.session(request)
        value = (
            recognition.job(session, job_id)
            or record_removals.job(session, job_id)
            or samples.job(session, job_id)
            or read_job(access, service, session, str(job_id))
        )
        return ApiReply(data=value, meta=response_meta(response, access.clock, revision=value.revision))

    @router.get("/consents/{consent_id}/policy")
    def policy(consent_id: UUID, request: Request, response: Response) -> ApiReply[ConsentPolicySnapshot]:
        value = service.policy(access.session(request), str(consent_id))
        return ApiReply(data=value, meta=response_meta(response, access.clock))
