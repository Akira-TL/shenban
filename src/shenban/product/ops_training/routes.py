from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from threading import Event, Thread
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, FastAPI, Header, Query, Request, Response
from starlette.concurrency import run_in_threadpool

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.ops_datasets.models import Digest
from shenban.product.ops_datasets.routes import Key, Limit, ProjectId, verify_key
from shenban.product.ops_datasets.service import Datasets
from shenban.product.ops_training.gateway import Scheduler
from shenban.product.ops_training.models import (
    InputSplit,
    Run,
    RunAction,
    RunCreate,
    RunStatus,
    RuntimeInput,
    TrainingOptions,
)
from shenban.product.ops_training.policy import TrainingPolicy
from shenban.product.ops_training.runtime import RuntimeInputs
from shenban.product.ops_training.schema import SCHEMA
from shenban.product.ops_training.service import TrainingRuns
from shenban.product.responses import ApiReply, response_meta

InputDigest = Annotated[Digest, Header(alias="X-Run-Input-Digest")]


def mount_ops_training(
    router: APIRouter,
    access: ProductAccess,
    datasets: Datasets,
    *,
    policy: TrainingPolicy | None = None,
    scheduler: Scheduler | None = None,
) -> TrainingRuns:
    with connect(access.settings) as conn:
        conn.executescript(SCHEMA)
    integration = scheduler or Scheduler()
    service = TrainingRuns(access, datasets, policy or TrainingPolicy(), integration)
    runtime = RuntimeInputs(service)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = Event()
        worker = Thread(
            target=service.cancellations.maintain, args=(stop,), name="ops-training-cancellation", daemon=True
        )
        worker.start()
        try:
            yield
        finally:
            stop.set()
            service.cancellations.wake.set()
            await run_in_threadpool(worker.join)

    training = APIRouter(lifespan=lifespan)

    def reply(run: Run, response: Response) -> ApiReply[Run]:
        return ApiReply(data=run, meta=response_meta(response, access.clock, revision=run.revision))

    @training.get("/ops/training-options")
    def options(project_id: ProjectId, request: Request, response: Response) -> ApiReply[TrainingOptions]:
        value = service.options(access.session(request), project_id)
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    @training.get("/ops/training-runs")
    def list_runs(
        project_id: ProjectId,
        request: Request,
        response: Response,
        q: Annotated[str, Query(max_length=80)] = "",
        status: RunStatus | None = None,
        dataset_version_id: Annotated[UUID | None, Query(alias="datasetVersionId")] = None,
        cursor: UUID | None = None,
        limit: Limit = 20,
    ) -> ApiReply[tuple[Run, ...]]:
        data, upcoming = service.list(
            access.session(request), project_id, q.strip(), status, dataset_version_id, cursor, limit
        )
        meta = response_meta(response, access.clock)
        meta.next_cursor, meta.has_more = upcoming, upcoming is not None
        return ApiReply(data=data, meta=meta)

    @training.get("/ops/training-runs/{run_id}")
    def get_run(run_id: UUID, project_id: ProjectId, request: Request, response: Response) -> ApiReply[Run]:
        return reply(service.read(access.session(request), project_id, run_id), response)

    @training.post("/ops/training-runs", status_code=202)
    def create(body: RunCreate, key: Key, request: Request, response: Response) -> ApiReply[Run]:
        meta = response_meta(response, access.clock)
        meta.operation_id = str(verify_key(request, key))
        data = service.create(access.write(request), body, key, meta.request_id)
        meta.revision = data.revision
        return ApiReply(data=data, meta=meta)

    @training.post("/ops/training-runs/{run_id}/cancel", status_code=202)
    def cancel(
        run_id: UUID,
        project_id: ProjectId,
        body: RunAction,
        key: Key,
        request: Request,
        response: Response,
    ) -> ApiReply[Run]:
        meta = response_meta(response, access.clock)
        meta.operation_id = str(verify_key(request, key))
        data = service.cancel(access.write(request), project_id, run_id, body, key, meta.request_id)
        meta.revision = data.revision
        return ApiReply(data=data, meta=meta)

    @training.post("/ops/training-runs/{run_id}/retry", status_code=202)
    def retry(
        run_id: UUID,
        project_id: ProjectId,
        body: RunAction,
        key: Key,
        request: Request,
        response: Response,
    ) -> ApiReply[Run]:
        meta = response_meta(response, access.clock)
        meta.operation_id = str(verify_key(request, key))
        data = service.retry(access.write(request), project_id, run_id, body, key, meta.request_id)
        meta.revision = data.revision
        return ApiReply(data=data, meta=meta)

    @training.post("/ops/training-runs/{run_id}/dispatch", status_code=202)
    def dispatch(run_id: UUID, project_id: ProjectId, request: Request, response: Response) -> ApiReply[Run]:
        return reply(service.resume_dispatch(access.write(request), project_id, run_id), response)

    @training.post("/ops/training-runs/{run_id}/sync")
    def sync(run_id: UUID, project_id: ProjectId, request: Request, response: Response) -> ApiReply[Run]:
        return reply(service.sync(access.write(request), project_id, run_id), response)

    @training.get("/ops/training-runs/{run_id}/inputs/{split}")
    def input_manifest(
        run_id: UUID, split: InputSplit, request: Request, response: Response, digest: InputDigest
    ) -> ApiReply[RuntimeInput]:
        integration.authorize_input(request, split)
        verify_digest(request, digest)
        return ApiReply(data=runtime.manifest(run_id, digest, split), meta=response_meta(response, access.clock))

    @training.get("/ops/training-runs/{run_id}/inputs/{split}/{sample_id}/audio")
    def input_audio(
        run_id: UUID, split: InputSplit, sample_id: UUID, request: Request, digest: InputDigest
    ) -> Response:
        integration.authorize_input(request, split)
        verify_digest(request, digest)
        content = runtime.audio(run_id, digest, split, sample_id)
        return Response(
            content,
            media_type="audio/wav",
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    router.include_router(training)
    return service


def verify_digest(request: Request, digest: str) -> None:
    if request.headers.getlist("x-run-input-digest") != [digest]:
        raise ProductError(403, "GRANT_DENIED", "请求须明确绑定一个已授权的运行输入摘要")
