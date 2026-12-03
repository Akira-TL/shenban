from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from threading import Event, Thread
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, FastAPI, Header, Request, Response
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from shenban.product.access import ProductAccess
from shenban.product.children.models import ConsentPurpose
from shenban.product.errors import ProductError
from shenban.product.organizations.access import organization_selection
from shenban.product.recording_uploads.deletion import dispose, request_deletion
from shenban.product.recording_uploads.lifecycle import maintain
from shenban.product.recording_uploads.models import (
    AssessmentRecordingRef,
    CompleteUpload,
    DeleteRecording,
    DeletionAccepted,
    JobAccepted,
    ReserveUpload,
    UploadContext,
    UploadReservation,
)
from shenban.product.recording_uploads.schema import initialize
from shenban.product.recording_uploads.service import UploadService
from shenban.product.recording_uploads.worker import process
from shenban.product.recordings.limits import RECOGNITION_DURATION_MS, pcm_size
from shenban.product.responses import ApiReply, response_meta

Organization = Annotated[UUID | None, Header(alias="X-Organization-ID")]


def unique(request: Request, name: str) -> None:
    if len(request.headers.getlist(name)) > 1:
        raise ProductError(422, "VALIDATION_FAILED", "同一请求只能提供一个对应标头")


def mount_recording_uploads(router: APIRouter, access: ProductAccess) -> None:
    initialize(access.settings)
    service = UploadService(access)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = Event()
        worker = Thread(target=maintain, args=(access, stop, service.scales), name="recording-uploads", daemon=True)
        worker.start()
        try:
            yield
        finally:
            stop.set()
            await run_in_threadpool(worker.join)

    uploads = APIRouter(lifespan=lifespan)

    @uploads.get("/children/{child_id}/recording-upload-context")
    def context(
        child_id: UUID, purpose: ConsentPurpose, request: Request, response: Response
    ) -> ApiReply[UploadContext]:
        if len(request.query_params.getlist("purpose")) != 1:
            raise ProductError(422, "VALIDATION_FAILED", "请选择唯一的录音用途")
        value = service.context(access.session(request), str(child_id), purpose)
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    @uploads.get("/assessments/{assessment_id}/questions/{question_id}/recording-context")
    def assessment_context(
        assessment_id: UUID,
        question_id: UUID,
        request: Request,
        response: Response,
        org_id: Annotated[UUID, Header(alias="X-Organization-ID")],
    ) -> ApiReply[UploadContext]:
        unique(request, "x-organization-id")
        reference = AssessmentRecordingRef(org_id=org_id, assessment_id=assessment_id, question_id=question_id)
        value = service.assessment_context(access.session(request), reference)
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    @uploads.post("/recordings/uploads", status_code=201)
    def reserve(
        body: ReserveUpload,
        request: Request,
        response: Response,
        idempotency_key: Annotated[str | None, Header()] = None,
        org_id: Organization = None,
    ) -> ApiReply[UploadReservation]:
        unique(request, "idempotency-key")
        value = service.reserve(access.write(request), body, idempotency_key, organization_selection(request, org_id))
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    @uploads.put(
        "/recordings/uploads/{upload_id}/content", status_code=204, max_body_size=pcm_size(RECOGNITION_DURATION_MS)
    )
    async def put(upload_id: UUID, request: Request, org_id: Organization = None) -> Response:
        for header in ("origin", "content-length", "content-type", "content-encoding", "x-csrf-token"):
            unique(request, header)
        session = await run_in_threadpool(access.write, request)
        selected = organization_selection(request, org_id)
        expected = await run_in_threadpool(service.expected, session, str(upload_id), selected)
        if (
            request.headers.get("content-type", "").lower() != "audio/wav"
            or request.headers.get("content-encoding", "identity").lower() != "identity"
        ):
            raise ProductError(415, "MEDIA_UNSUPPORTED", "请提交未经传输压缩的audio/wav录音")
        length = request.headers.get("content-length")
        if length is not None:
            if not length.isascii() or not length.isdecimal() or len(length) > 16:
                raise ProductError(422, "VALIDATION_FAILED", "录音请求的长度标头无效")
            if int(length) > expected:
                raise ProductError(413, "FILE_TOO_LARGE", "录音超过本次上传允许的大小")
            if int(length) != expected:
                raise ProductError(422, "VALIDATION_FAILED", "录音请求长度与预留大小不符")
        data = bytearray()
        try:
            async for chunk in request.stream():
                if len(chunk) > expected - len(data):
                    raise ProductError(413, "FILE_TOO_LARGE", "录音超过本次上传允许的大小")
                data.extend(chunk)
        except ClientDisconnect:
            raise ProductError(400, "UPLOAD_INTERRUPTED", "上传中断，请重新提交录音") from None
        await run_in_threadpool(service.put, session, str(upload_id), bytes(data), selected)
        return Response(status_code=204, headers={"Cache-Control": "no-store"})

    @uploads.post("/recordings/uploads/{upload_id}/complete", status_code=202)
    def complete(
        upload_id: UUID,
        body: CompleteUpload,
        request: Request,
        response: Response,
        tasks: BackgroundTasks,
        idempotency_key: Annotated[str | None, Header()] = None,
        org_id: Organization = None,
    ) -> ApiReply[JobAccepted]:
        unique(request, "idempotency-key")
        value = service.complete(
            access.write(request), str(upload_id), body, idempotency_key, organization_selection(request, org_id)
        )
        tasks.add_task(process, access, value.job_id, service.scales)
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    @uploads.delete("/recordings/uploads/{upload_id}", status_code=204)
    def cancel(upload_id: UUID, request: Request, org_id: Organization = None) -> Response:
        service.cancel(access.write(request), str(upload_id), organization_selection(request, org_id))
        return Response(status_code=204, headers={"Cache-Control": "no-store"})

    @uploads.delete("/recordings/{recording_id}", status_code=202)
    def delete_recording(
        recording_id: UUID,
        body: DeleteRecording,
        request: Request,
        response: Response,
        tasks: BackgroundTasks,
        idempotency_key: Annotated[str | None, Header()] = None,
    ) -> ApiReply[DeletionAccepted]:
        unique(request, "idempotency-key")
        session = access.write(request)
        meta = response_meta(response, access.clock)
        value = request_deletion(access, session, str(recording_id), body, idempotency_key, meta.request_id)
        meta.server_time = access.clock()
        tasks.add_task(dispose, access, value.deletion_job_id)
        return ApiReply(data=value, meta=meta)

    router.include_router(uploads)
