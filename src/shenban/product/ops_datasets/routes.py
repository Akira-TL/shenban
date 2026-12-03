from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.database import connect
from shenban.product.errors import ProductError
from shenban.product.ops_datasets import store
from shenban.product.ops_datasets.models import (
    ConsentSnapshot,
    Dataset,
    DatasetBlock,
    DatasetCreate,
    DatasetFreeze,
    DatasetReview,
    ExpectedRevision,
    IsolationReport,
    SampleCandidate,
    SampleSelection,
    Split,
)
from shenban.product.ops_datasets.policy import ProjectAuthority, ProjectView, SpeakerAuthority
from shenban.product.ops_datasets.schema import SCHEMA
from shenban.product.ops_datasets.service import Datasets
from shenban.product.responses import ApiReply, response_meta

ProjectId = Annotated[UUID, Query(alias="projectId")]
Limit = Annotated[int, Query(ge=1, le=100)]
Key = Annotated[UUID, Header(alias="Idempotency-Key")]


def verify_key(request: Request, key: UUID) -> UUID:
    if request.headers.getlist("idempotency-key") != [str(key)] or key.int == 0:
        raise ProductError(422, "VALIDATION_FAILED", "请使用唯一的有效操作编号")
    return key


def mount_ops_datasets(
    router: APIRouter,
    access: ProductAccess,
    *,
    authority: ProjectAuthority | None = None,
    speakers: SpeakerAuthority | None = None,
) -> Datasets:
    with connect(access.settings) as conn:
        conn.executescript(SCHEMA)
    projects = authority or ProjectAuthority(access)
    service = Datasets(access, projects, speakers or SpeakerAuthority())

    def reply[Item](
        result: Item, response: Response, *, cursor: str | None = None, revision: int | None = None
    ) -> ApiReply[Item]:
        meta = response_meta(response, access.clock, revision=revision)
        meta.next_cursor, meta.has_more = cursor, cursor is not None
        return ApiReply(data=result, meta=meta)

    @router.get("/ops/projects")
    def list_projects(request: Request, response: Response) -> ApiReply[tuple[ProjectView, ...]]:
        session = access.session(request)
        with store.transaction(access.settings) as conn:
            return reply(projects.projects(conn, session), response)

    @router.get("/ops/datasets/eligible-samples")
    def samples(
        project_id: ProjectId,
        request: Request,
        response: Response,
        cursor: UUID | None = None,
        limit: Limit = 20,
    ) -> ApiReply[tuple[SampleCandidate, ...]]:
        session = access.session(request)
        with store.transaction(access.settings) as conn:
            scope = projects.require(conn, session, project_id, "ops.datasets.write")
            values, upcoming = service.evidence.candidates(conn, scope, cursor, limit)
            access.identities.current_identity(conn, session, access.clock())
            return reply(values, response, cursor=upcoming)

    @router.post("/ops/datasets/consent-snapshots", status_code=201)
    def prepare(
        body: SampleSelection,
        request: Request,
        response: Response,
        key: Key,
    ) -> ApiReply[ConsentSnapshot]:
        meta = response_meta(response, access.clock)
        meta.operation_id = str(verify_key(request, key))
        return ApiReply(data=service.prepare(access.write(request), body, key, meta.request_id), meta=meta)

    @router.get("/ops/datasets")
    def datasets(
        project_id: ProjectId,
        request: Request,
        response: Response,
        q: Annotated[str, Query(max_length=80)] = "",
        split: Split | None = None,
        cursor: UUID | None = None,
        limit: Limit = 20,
    ) -> ApiReply[tuple[Dataset, ...]]:
        values, upcoming = service.list(access.session(request), project_id, q.strip(), split, cursor, limit)
        return reply(values, response, cursor=upcoming)

    @router.post("/ops/datasets", status_code=201)
    def create(body: DatasetCreate, request: Request, response: Response, key: Key) -> ApiReply[Dataset]:
        meta = response_meta(response, access.clock)
        meta.operation_id = str(verify_key(request, key))
        result = service.create(access.write(request), body, key, meta.request_id)
        meta.revision = result.revision
        return ApiReply(data=result, meta=meta)

    @router.get("/ops/datasets/{dataset_version_id}")
    def dataset(
        dataset_version_id: UUID,
        project_id: ProjectId,
        request: Request,
        response: Response,
    ) -> ApiReply[Dataset]:
        result = service.read(access.session(request), project_id, dataset_version_id)
        return reply(result, response, revision=result.revision)

    @router.post("/ops/datasets/{dataset_version_id}/review")
    def review(
        dataset_version_id: UUID,
        project_id: ProjectId,
        body: DatasetReview,
        request: Request,
        response: Response,
        key: Key,
    ) -> ApiReply[Dataset]:
        meta = response_meta(response, access.clock)
        meta.operation_id = str(verify_key(request, key))
        value = service.review(access.write(request), project_id, dataset_version_id, body, key, meta.request_id)
        meta.revision = value.revision
        return ApiReply(data=value, meta=meta)

    @router.post("/ops/datasets/{dataset_version_id}/isolation-checks", status_code=201)
    def check(
        dataset_version_id: UUID,
        project_id: ProjectId,
        body: ExpectedRevision,
        request: Request,
        response: Response,
        key: Key,
    ) -> ApiReply[IsolationReport]:
        meta = response_meta(response, access.clock)
        meta.operation_id = str(verify_key(request, key))
        value = service.check_isolation(
            access.write(request), project_id, dataset_version_id, body, key, meta.request_id
        )
        return ApiReply(data=value, meta=meta)

    @router.post("/ops/datasets/{dataset_version_id}/freeze")
    def freeze(
        dataset_version_id: UUID,
        project_id: ProjectId,
        body: DatasetFreeze,
        request: Request,
        response: Response,
        key: Key,
    ) -> ApiReply[Dataset]:
        meta = response_meta(response, access.clock)
        meta.operation_id = str(verify_key(request, key))
        value = service.freeze(access.write(request), project_id, dataset_version_id, body, key, meta.request_id)
        meta.revision = value.revision
        return ApiReply(data=value, meta=meta)

    @router.post("/ops/datasets/{dataset_version_id}/block")
    def block(
        dataset_version_id: UUID,
        project_id: ProjectId,
        body: DatasetBlock,
        request: Request,
        response: Response,
        key: Key,
    ) -> ApiReply[Dataset]:
        meta = response_meta(response, access.clock)
        meta.operation_id = str(verify_key(request, key))
        value = service.block(access.write(request), project_id, dataset_version_id, body, key, meta.request_id)
        meta.revision = value.revision
        return ApiReply(data=value, meta=meta)

    return service
