from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from threading import Event, Thread
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, FastAPI, Header, Request, Response
from starlette.concurrency import run_in_threadpool

from shenban.product.adaptation.models import (
    Accepted,
    AdaptationCommand,
    AdaptationJob,
    BuildPreview,
    BuildRequest,
)
from shenban.product.adaptation.service import Adaptation
from shenban.product.adaptation.worker import maintain
from shenban.product.collections.routes import operation_key
from shenban.product.collections.samples.service import Samples
from shenban.product.personal_voice.build import VoiceBuilds
from shenban.product.personal_voice.models import BuildRequest as VoiceBuildRequest
from shenban.product.personal_voice.models import JobCommand, VoiceJob
from shenban.product.responses import ApiReply, response_meta


def mount_adaptation(router: APIRouter, samples: Samples, voice_builds: VoiceBuilds) -> Adaptation:
    service = Adaptation(samples)
    access = service.access

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = Event()
        worker = Thread(target=maintain, args=(service, stop, service.wake), name="personal-adaptation", daemon=True)
        worker.start()
        try:
            yield
        finally:
            stop.set()
            service.wake.set()
            await run_in_threadpool(worker.join)

    adaptation = APIRouter(lifespan=lifespan)

    @adaptation.get("/collections/{collection_id}/build")
    def preview(collection_id: UUID, request: Request, response: Response) -> ApiReply[BuildPreview]:
        result = service.preview(access.session(request), collection_id)
        return ApiReply(data=result, meta=response_meta(response, access.clock, revision=result.collection_revision))

    @adaptation.post("/collections/{collection_id}/build", status_code=202)
    def build(
        collection_id: UUID,
        body: Annotated[BuildRequest | VoiceBuildRequest, Body(discriminator="purpose")],
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID, Header()],
    ) -> ApiReply[Accepted]:
        session = access.write(request)
        key = operation_key(request, idempotency_key)
        meta = response_meta(response, access.clock)
        queued: AdaptationJob | VoiceJob
        if isinstance(body, VoiceBuildRequest):
            queued = voice_builds.create(session, collection_id, body, key, meta.request_id)
            wake = voice_builds.wake
        else:
            queued = service.build(session, collection_id, body, key, meta.request_id)
            wake = service.wake
        meta.operation_id, meta.revision, meta.server_time = str(key), queued.revision, access.clock()
        wake.set()
        return ApiReply(data=Accepted(job_id=queued.job_id), meta=meta)

    @adaptation.post("/jobs/{job_id}/cancel", status_code=202)
    def cancel(
        job_id: UUID,
        body: AdaptationCommand,
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID, Header()],
    ) -> ApiReply[AdaptationJob | VoiceJob]:
        session = access.write(request)
        key = operation_key(request, idempotency_key)
        meta = response_meta(response, access.clock)
        job: AdaptationJob | VoiceJob
        if voice_builds.job(session, job_id) is not None:
            command = JobCommand(expected_revision=body.expected_revision, reason=body.reason)
            job = voice_builds.command(session, job_id, "cancel", command, key, meta.request_id)
            wake = voice_builds.wake
        else:
            job = service.command(session, job_id, "cancel", body, key, meta.request_id)
            wake = service.wake
        meta.operation_id, meta.revision, meta.server_time = str(key), job.revision, access.clock()
        wake.set()
        return ApiReply(data=job, meta=meta)

    router.include_router(adaptation)
    return service
