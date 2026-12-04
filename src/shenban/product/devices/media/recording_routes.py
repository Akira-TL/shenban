from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from threading import Event, Thread
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, FastAPI, Header, Request, Response
from starlette.concurrency import run_in_threadpool

from shenban.product.database import connect
from shenban.product.devices.bindings import DeviceBindings
from shenban.product.devices.media.recording_audio import RecordedAudio
from shenban.product.devices.media.recording_contract import (
    CaptureCapability,
    CaptureView,
    ReserveCapture,
    StartCapture,
    StopCapture,
)
from shenban.product.devices.media.recording_service import DeviceRecordings
from shenban.product.devices.media.recording_store import initialize
from shenban.product.devices.media.recording_withdrawal import WithdrawnRecordingStops
from shenban.product.devices.models import Revision
from shenban.product.errors import ApiModel, ProductError
from shenban.product.recording_uploads.service import UploadService
from shenban.product.responses import ApiReply, response_meta

RequestKey = Annotated[UUID, Header(alias="Idempotency-Key")]


class ConfirmedAudio(ApiModel):
    expected_revision: Revision
    stopped_receipt_id: UUID


def same_key(request: Request, key: UUID, expected: UUID) -> None:
    if key.int == 0 or request.headers.getlist("idempotency-key") != [str(key)] or key != expected:
        raise ProductError(422, "VALIDATION_FAILED", "操作编号须与本次外设录音或指令编号一致")


def mount_device_recordings(router: APIRouter, bindings: DeviceBindings, uploads: UploadService) -> DeviceRecordings:
    access = bindings.access
    with connect(access.settings) as conn:
        initialize(conn)
    service = DeviceRecordings(bindings, uploads)
    audio = RecordedAudio(service)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if not bindings.adapter.configured:
            yield
            return
        stop = Event()
        stops = WithdrawnRecordingStops(service)
        worker = Thread(target=stops.maintain, args=(stop,), name="device-recording-withdrawals", daemon=True)
        worker.start()
        try:
            yield
        finally:
            stop.set()
            await run_in_threadpool(worker.join)

    routes = APIRouter(lifespan=lifespan)

    @routes.get("/device-bindings/{binding_id}/recording-capability")
    def capability(binding_id: UUID, request: Request, response: Response) -> ApiReply[CaptureCapability]:
        data = service.capability(access.session(request), binding_id)
        return ApiReply(data=data, meta=response_meta(response, access.clock))

    @routes.get("/device-bindings/{binding_id}/recordings/current")
    def current(binding_id: UUID, request: Request, response: Response) -> ApiReply[CaptureView | None]:
        data = service.current(access.session(request), binding_id)
        return ApiReply(data=data, meta=response_meta(response, access.clock))

    @routes.post("/device-bindings/{binding_id}/recordings", status_code=201)
    def reserve(
        binding_id: UUID,
        body: ReserveCapture,
        request: Request,
        response: Response,
        key: RequestKey,
    ) -> ApiReply[CaptureView]:
        same_key(request, key, body.capture_id)
        value = service.reserve(access.write(request), binding_id, body)
        meta = response_meta(response, access.clock, revision=value.revision)
        meta.operation_id = str(key)
        return ApiReply(data=value, meta=meta)

    @routes.post("/device-recordings/{capture_id}/start", status_code=202)
    def start(
        capture_id: UUID,
        body: StartCapture,
        request: Request,
        response: Response,
        key: RequestKey,
    ) -> ApiReply[CaptureView]:
        same_key(request, key, body.command_id)
        meta = response_meta(response, access.clock)
        data = service.start(access.write(request), capture_id, body, meta.request_id)
        meta.server_time, meta.revision, meta.operation_id = access.clock(), data.revision, str(key)
        return ApiReply(data=data, meta=meta)

    @routes.post("/device-recordings/{capture_id}/stop", status_code=202)
    def stop(
        capture_id: UUID,
        body: StopCapture,
        request: Request,
        response: Response,
        key: RequestKey,
    ) -> ApiReply[CaptureView]:
        same_key(request, key, body.command_id)
        meta = response_meta(response, access.clock)
        data = service.stop(access.write(request), capture_id, body, meta.request_id)
        meta.server_time, meta.revision, meta.operation_id = access.clock(), data.revision, str(key)
        return ApiReply(data=data, meta=meta)

    @routes.get("/device-recordings/{capture_id}")
    def status(capture_id: UUID, request: Request, response: Response) -> ApiReply[CaptureView]:
        data = service.status(access.session(request), capture_id)
        return ApiReply(data=data, meta=response_meta(response, access.clock, revision=data.revision))

    @routes.post("/device-recordings/{capture_id}/audio")
    def signed_wav(capture_id: UUID, body: ConfirmedAudio, request: Request) -> Response:
        data, manifest = audio.read(
            access.write(request),
            capture_id,
            body.expected_revision,
            body.stopped_receipt_id,
        )
        return Response(
            data,
            media_type=manifest.mime,
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    router.include_router(routes)
    return service
