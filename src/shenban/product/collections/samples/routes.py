from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from threading import Event, Thread
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, FastAPI, Header, Request, Response
from starlette.concurrency import run_in_threadpool

from shenban.product.access import ProductAccess
from shenban.product.collections.plans.catalog import CollectionPlanCatalog
from shenban.product.collections.routes import operation_key
from shenban.product.collections.samples.confirmation import confirm
from shenban.product.collections.samples.models import (
    CaptureContext,
    Confirmation,
    ConfirmSample,
    RemoveSample,
    SampleAccepted,
    SubmitSample,
)
from shenban.product.collections.samples.removal import remove
from shenban.product.collections.samples.service import Samples
from shenban.product.collections.samples.worker import maintain
from shenban.product.recording_uploads.service import UploadService
from shenban.product.responses import ApiReply, response_meta


def mount_collection_samples(
    router: APIRouter, access: ProductAccess, plans: CollectionPlanCatalog, uploads: UploadService
) -> Samples:
    service = Samples(access, plans, uploads)
    wake = Event()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = Event()
        worker = Thread(target=maintain, args=(service, stop, wake), name="sample-quality", daemon=True)
        worker.start()
        try:
            yield
        finally:
            stop.set()
            wake.set()
            await run_in_threadpool(worker.join)

    samples = APIRouter(lifespan=lifespan)

    @samples.get("/collections/{collection_id}/capture")
    def capture(collection_id: UUID, request: Request, response: Response) -> ApiReply[CaptureContext]:
        result = service.capture(access.session(request), collection_id)
        meta = response_meta(response, access.clock, revision=result.collection.revision)
        return ApiReply(data=result, meta=meta)

    @samples.post("/collections/{collection_id}/samples", status_code=202)
    def submit(
        collection_id: UUID,
        body: SubmitSample,
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID, Header()],
    ) -> ApiReply[SampleAccepted]:
        session = access.write(request)
        key = operation_key(request, idempotency_key)
        meta = response_meta(response, access.clock, revision=1)
        result = service.submit(session, collection_id, body, key, meta.request_id)
        meta.operation_id, meta.server_time = str(key), access.clock()
        wake.set()
        return ApiReply(data=result, meta=meta)

    @samples.post("/samples/{sample_id}/confirm")
    def confirm_sample(
        sample_id: UUID,
        body: ConfirmSample,
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID, Header()],
    ) -> ApiReply[Confirmation]:
        session = access.write(request)
        key = operation_key(request, idempotency_key)
        meta = response_meta(response, access.clock)
        result = confirm(service, session, sample_id, body, key, meta.request_id)
        meta.revision, meta.operation_id, meta.server_time = result.sample.revision, str(key), access.clock()
        return ApiReply(data=result, meta=meta)

    @samples.delete("/samples/{sample_id}", status_code=204)
    def remove_sample(
        sample_id: UUID,
        body: RemoveSample,
        request: Request,
        idempotency_key: Annotated[UUID, Header()],
    ) -> Response:
        session = access.write(request)
        key = operation_key(request, idempotency_key)
        response = Response(status_code=204)
        meta = response_meta(response, access.clock)
        remove(service, session, sample_id, body, key, meta.request_id)
        return response

    router.include_router(samples)
    return service
