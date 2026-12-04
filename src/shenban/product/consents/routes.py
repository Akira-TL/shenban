from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.adaptation.models import AdaptationCommand, AdaptationJob
from shenban.product.adaptation.service import Adaptation
from shenban.product.collections.routes import operation_key
from shenban.product.collections.samples.models import QualityJob
from shenban.product.collections.samples.service import Samples
from shenban.product.consents.issuance.models import ConsentPolicySnapshot
from shenban.product.consents.issuance.routes import mount_consent_issuance
from shenban.product.consents.models import ConsentImpactJob, RevokeConsent, RevokedConsent
from shenban.product.consents.service import ConsentService
from shenban.product.expression_records.deletion import ExpressionRecordRemovals, RecordRemovalJob
from shenban.product.expression_sessions.recognition.models import RecognitionJob, RetryVersion
from shenban.product.expression_sessions.recognition.repository import missing
from shenban.product.expression_sessions.recognition.service import ExpressionRecognition
from shenban.product.personal_voice.build import VoiceBuilds
from shenban.product.personal_voice.models import JobCommand, VoiceJob
from shenban.product.recording_uploads.jobs import read_job
from shenban.product.recording_uploads.models import RecordingDeletionJob, RecordingJob
from shenban.product.responses import ApiReply, response_meta


def mount_consents(
    router: APIRouter,
    access: ProductAccess,
    recognition: ExpressionRecognition,
    record_removals: ExpressionRecordRemovals,
    samples: Samples,
    adaptation: Adaptation,
    voice_builds: VoiceBuilds,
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
        ConsentImpactJob
        | RecordingJob
        | RecordingDeletionJob
        | RecognitionJob
        | RecordRemovalJob
        | QualityJob
        | AdaptationJob
        | VoiceJob
    ]:
        session = access.session(request)
        value = (
            recognition.job(session, job_id)
            or record_removals.job(session, job_id)
            or samples.job(session, job_id)
            or adaptation.job(session, job_id)
            or voice_builds.job(session, job_id)
            or read_job(access, service, session, str(job_id))
        )
        return ApiReply(data=value, meta=response_meta(response, access.clock, revision=value.revision))

    @router.get("/children/{child_id}/service-withdrawals/latest")
    def service_withdrawal(
        child_id: UUID,
        request: Request,
        response: Response,
        consent_id: Annotated[UUID | None, Query(alias="consentId")] = None,
    ) -> ApiReply[ConsentImpactJob | None]:
        value = service.service_withdrawal(
            access.session(request), str(child_id), str(consent_id) if consent_id is not None else None
        )
        meta = response_meta(response, access.clock, revision=value.revision if value is not None else None)
        return ApiReply(data=value, meta=meta)

    @router.post("/jobs/{job_id}/retry", status_code=202)
    def retry(
        job_id: UUID,
        body: RetryVersion,
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID, Header()],
    ) -> ApiReply[RecognitionJob | AdaptationJob | VoiceJob]:
        session = access.write(request)
        meta = response_meta(response, access.clock)
        data: RecognitionJob | AdaptationJob | VoiceJob | None
        if adaptation.job(session, job_id) is not None:
            command = AdaptationCommand(expected_revision=body.expected_revision, reason=body.reason)
            key = operation_key(request, idempotency_key)
            data = adaptation.command(session, job_id, "retry", command, key, meta.request_id)
            adaptation.wake.set()
        elif voice_builds.job(session, job_id) is not None:
            voice_command = JobCommand(expected_revision=body.expected_revision, reason=body.reason)
            key = operation_key(request, idempotency_key)
            data = voice_builds.command(session, job_id, "retry", voice_command, key, meta.request_id)
            voice_builds.wake.set()
        else:
            accepted, _ = recognition.enqueue(
                session,
                job_id,
                body.expected_revision,
                idempotency_key,
                meta.request_id,
                retry=True,
                reason=body.reason,
            )
            data = recognition.job(session, accepted.inference_job_id)
            if data is None:
                raise missing()
        meta.revision, meta.operation_id, meta.server_time = data.revision, str(idempotency_key), access.clock()
        return ApiReply(data=data, meta=meta)

    @router.get("/consents/{consent_id}/policy")
    def policy(consent_id: UUID, request: Request, response: Response) -> ApiReply[ConsentPolicySnapshot]:
        value = service.policy(access.session(request), str(consent_id))
        return ApiReply(data=value, meta=response_meta(response, access.clock))
