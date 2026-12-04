from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from threading import Event, Thread
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, FastAPI, Header, Query, Request, Response
from starlette.concurrency import run_in_threadpool

from shenban.product.access import ProductAccess
from shenban.product.deletion_requests import repository, service
from shenban.product.deletion_requests.inventory import impact_summary
from shenban.product.deletion_requests.models import (
    DeletionAvailability,
    DeletionPreview,
    DeletionReceipt,
    DeletionSubject,
    PreviewRequest,
    SubmitDeletion,
    VerifiedDeletion,
    VerifyDeletion,
)
from shenban.product.deletion_requests.proofs import available_types, scope_for, verify
from shenban.product.deletion_requests.whole_child import is_closed, require_open
from shenban.product.deletion_requests.worker import maintain
from shenban.product.devices.adapter import DeviceAdapter
from shenban.product.devices.media.erasure_binding_worker import ErasureBindingWorker
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.repository import transaction
from shenban.product.grants.ownership import require_owner
from shenban.product.responses import ApiReply, response_meta


def mount_deletion_requests(router: APIRouter, access: ProductAccess, adapter: DeviceAdapter | None = None) -> None:
    wake = Event()
    bindings = ErasureBindingWorker(access, adapter) if adapter is not None and adapter.configured else None

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = Event()
        worker = Thread(
            target=maintain, args=(access, stop, wake, bindings), name="data-deletion-requests", daemon=True
        )
        worker.start()
        try:
            yield
        finally:
            stop.set()
            wake.set()
            await run_in_threadpool(worker.join)

    deletion = APIRouter(prefix="/deletion-requests", lifespan=lifespan)

    @deletion.get("/subjects")
    def subjects(request: Request, response: Response) -> ApiReply[tuple[DeletionSubject, ...]]:
        descriptions = service.subjects(access, access.session(request))
        return ApiReply(data=descriptions, meta=response_meta(response, access.clock))

    @deletion.get("/availability")
    def availability(
        child_id: Annotated[UUID, Query(alias="childId")], request: Request, response: Response
    ) -> ApiReply[DeletionAvailability]:
        session = access.session(request)
        with transaction(access.settings) as connection:
            now = access.clock()
            owner = require_owner(
                connection,
                access.settings,
                access.identities,
                session,
                str(child_id),
                now,
                include_archived=True,
            )
            supported = () if is_closed(connection, str(child_id)) else available_types(access, owner, now)
        mode = "trusted_guardian" if owner.data_origin == "real" else "local_credential"
        return ApiReply(
            data=DeletionAvailability(
                child_id=child_id,
                resource_types=supported,
                verification_mode=mode if supported else "unavailable",
            ),
            meta=response_meta(response, access.clock),
        )

    @deletion.post("/preview")
    def preview(body: PreviewRequest, request: Request, response: Response) -> ApiReply[DeletionPreview]:
        session = access.write(request)
        scope = scope_for(body)
        with transaction(access.settings) as connection:
            require_owner(
                connection,
                access.settings,
                access.identities,
                session,
                str(body.child_id),
                access.clock(),
                include_archived=True,
            )
            require_open(connection, str(body.child_id))
            summary = impact_summary(connection, scope)
        return ApiReply(
            data=DeletionPreview(
                child_id=scope.child_id,
                resource_types=scope.resource_types,
                impact_summary=summary,
                voice_version_id=scope.voice_version_id,
            ),
            meta=response_meta(response, access.clock),
        )

    @deletion.post("/verification", status_code=201)
    def verification(body: VerifyDeletion, request: Request, response: Response) -> ApiReply[VerifiedDeletion]:
        session = access.write(request)
        access.identities.check_exchange_limit(request.client.host if request.client else "unknown", access.clock())
        result = verify(access, session, body)
        return ApiReply(data=result, meta=response_meta(response, access.clock))

    @deletion.post("", status_code=202)
    def submit(
        body: SubmitDeletion,
        request: Request,
        response: Response,
        idempotency_key: Annotated[UUID, Header()],
    ) -> ApiReply[DeletionReceipt]:
        if len(request.headers.getlist("idempotency-key")) != 1:
            raise ProductError(422, "VALIDATION_FAILED", "同一申请只能提供一个操作标识")
        session = access.write(request)
        meta = response_meta(response, access.clock)
        result = service.submit(access, session, body, idempotency_key, meta.request_id)
        meta.operation_id, meta.revision, meta.server_time = str(idempotency_key), result.job.revision, access.clock()
        wake.set()
        return ApiReply(data=result, meta=meta)

    @deletion.get("/operations/{operation_id}")
    def operation(
        operation_id: UUID, child_id: Annotated[UUID, Query(alias="childId")], request: Request, response: Response
    ) -> ApiReply[DeletionReceipt]:
        result = service.read_operation(access, access.session(request), child_id, operation_id)
        meta = response_meta(response, access.clock, revision=result.job.revision)
        meta.operation_id = str(operation_id)
        return ApiReply(data=result, meta=meta)

    @deletion.get("/latest")
    def latest(
        child_id: Annotated[UUID, Query(alias="childId")],
        request: Request,
        response: Response,
        resource_type: Annotated[Literal["voice_profiles"] | None, Query(alias="resourceType")] = None,
        voice_version_id: Annotated[UUID | None, Query(alias="voiceVersionId")] = None,
    ) -> ApiReply[DeletionReceipt | None]:
        if any(len(request.query_params.getlist(name)) > 1 for name in ("resourceType", "voiceVersionId")):
            raise ProductError(422, "VALIDATION_FAILED", "每项资料范围查询参数只能出现一次")
        if resource_type is None and voice_version_id is not None:
            raise ProductError(422, "VALIDATION_FAILED", "查询指定声线版本须选择声线资料类型")
        session = access.session(request)
        if resource_type is None:
            result = service.read_latest(access, session, child_id)
        else:
            scope = PreviewRequest(
                child_id=child_id, resource_types=(resource_type,), voice_version_id=voice_version_id
            )
            with transaction(access.settings) as connection:
                owner = require_owner(
                    connection,
                    access.settings,
                    access.identities,
                    session,
                    str(child_id),
                    access.clock(),
                    include_archived=True,
                )
                row = repository.latest(connection, owner, scope=scope)
                result = repository.receipt(connection, row) if row is not None else None
        return ApiReply(data=result, meta=response_meta(response, access.clock))

    @deletion.get("/{job_id}")
    def job(job_id: UUID, request: Request, response: Response) -> ApiReply[DeletionReceipt]:
        result = service.read(access, access.session(request), job_id)
        return ApiReply(data=result, meta=response_meta(response, access.clock, revision=result.job.revision))

    router.include_router(deletion)
