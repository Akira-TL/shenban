from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from threading import Event, Thread
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, FastAPI, Header, Request, Response
from starlette.concurrency import run_in_threadpool

from shenban.product.access import ProductAccess
from shenban.product.expression_sessions.models import ExpressionSession
from shenban.product.expression_sessions.recognition.models import (
    ExpectedVersion,
    InferenceAccepted,
    RecognitionJob,
    RetryVersion,
)
from shenban.product.expression_sessions.recognition.repository import missing
from shenban.product.expression_sessions.recognition.service import ExpressionRecognition
from shenban.product.expression_sessions.recognition.worker import maintain
from shenban.product.responses import ApiReply, response_meta

Operation = Annotated[UUID, Header()]


def mount_recognition(router: APIRouter, access: ProductAccess, service: ExpressionRecognition) -> None:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        engine = service.engine
        if engine is None:
            yield
            return
        stop = Event()
        worker = Thread(target=maintain, args=(service, engine, stop), name="expression-recognition", daemon=True)
        worker.start()
        try:
            yield
        finally:
            stop.set()
            await run_in_threadpool(worker.join, 2)

    recognition = APIRouter(lifespan=lifespan)

    @recognition.post("/expression-sessions/{session_id}/recognize", status_code=202)
    def recognize(
        session_id: UUID,
        body: ExpectedVersion,
        request: Request,
        response: Response,
        idempotency_key: Operation,
    ) -> ApiReply[InferenceAccepted]:
        session = access.write(request)
        meta = response_meta(response, access.clock)
        data, meta.revision = service.enqueue(
            session,
            session_id,
            body.expected_revision,
            idempotency_key,
            meta.request_id,
        )
        meta.operation_id, meta.server_time = str(idempotency_key), access.clock()
        return ApiReply(data=data, meta=meta)

    @recognition.post("/jobs/{job_id}/retry", status_code=202)
    def retry(
        job_id: UUID,
        body: RetryVersion,
        request: Request,
        response: Response,
        idempotency_key: Operation,
    ) -> ApiReply[RecognitionJob]:
        session = access.write(request)
        meta = response_meta(response, access.clock)
        accepted, _ = service.enqueue(
            session,
            job_id,
            body.expected_revision,
            idempotency_key,
            meta.request_id,
            retry=True,
            reason=body.reason,
        )
        data = service.job(session, accepted.inference_job_id)
        if data is None:
            raise missing()
        meta.revision, meta.operation_id, meta.server_time = data.revision, str(idempotency_key), access.clock()
        return ApiReply(data=data, meta=meta)

    @recognition.post("/expression-sessions/{session_id}/cancel")
    def cancel(
        session_id: UUID,
        body: ExpectedVersion,
        request: Request,
        response: Response,
        idempotency_key: Operation,
    ) -> ApiReply[ExpressionSession]:
        session = access.write(request)
        meta = response_meta(response, access.clock)
        data = service.cancel(session, session_id, body.expected_revision, idempotency_key, meta.request_id)
        meta.revision, meta.operation_id, meta.server_time = data.revision, str(idempotency_key), access.clock()
        return ApiReply(data=data, meta=meta)

    router.include_router(recognition)
