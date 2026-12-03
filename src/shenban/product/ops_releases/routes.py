from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.errors import ProductError
from shenban.product.ops_datasets.service import Datasets
from shenban.product.ops_models.access import Operation, Organization, key_header, require, transaction
from shenban.product.ops_models.contracts import Environment
from shenban.product.ops_monitoring.alerts import initialize as initialize_alerts
from shenban.product.ops_releases import store
from shenban.product.ops_releases.contracts import (
    CreateRelease,
    DeploymentOperation,
    Promote,
    Release,
    ReleaseDetail,
    ReviewRelease,
    Rollback,
    State,
)
from shenban.product.ops_releases.service import Releases
from shenban.product.ops_releases.sources import require_live_sources
from shenban.product.organizations.access import organization_selection
from shenban.product.responses import ApiReply, response_meta


def mount_ops_releases(router: APIRouter, access: ProductAccess, datasets: Datasets | None = None) -> Releases:
    service = Releases(access, datasets)
    initialize_alerts(access.settings)

    @router.get("/ops/releases")
    def releases(
        request: Request,
        response: Response,
        org_id: Organization = None,
        environment: Environment | None = None,
        status: State | None = None,
        cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> ApiReply[tuple[Release, ...]]:
        session = access.session(request)
        with transaction(access.settings) as conn:
            principal = require(conn, access, session, organization_selection(request, org_id), "ops.releases.read")
            values = store.list_releases(conn, principal.org_id, cursor, environment, status, limit + 1)
        meta = response_meta(response, access.clock)
        meta.has_more = len(values) > limit
        meta.next_cursor = str(values[limit - 1].release_id) if meta.has_more else None
        return ApiReply(data=values[:limit], meta=meta)

    @router.post("/ops/releases", status_code=201)
    def create(
        body: CreateRelease,
        request: Request,
        response: Response,
        idempotency_key: Operation,
        org_id: Organization = None,
    ) -> ApiReply[Release]:
        session = access.write(request)
        key_header(request)
        meta = response_meta(response, access.clock)
        value = service.create(session, organization_selection(request, org_id), body, idempotency_key, meta.request_id)
        meta.revision = value.revision
        return ApiReply(data=value, meta=meta)

    @router.get("/ops/releases/{release_id}")
    def detail(
        release_id: UUID, request: Request, response: Response, org_id: Organization = None
    ) -> ApiReply[ReleaseDetail]:
        session = access.session(request)
        with transaction(access.settings) as conn:
            principal = require(conn, access, session, organization_selection(request, org_id), "ops.releases.read")
            saved = store.read(conn, principal.org_id, release_id)
            issue: Literal["RELEASE_SOURCES_BLOCKED"] | None = None
            if saved.state in ("pending_review", "approved", "canary", "full", "deployment_failed"):
                try:
                    require_live_sources(conn, service.datasets, principal.org_id, saved.evidence, access.clock())
                except ProductError as error:
                    if error.code != "RELEASE_SOURCES_BLOCKED":
                        raise
                    issue = "RELEASE_SOURCES_BLOCKED"
            value = ReleaseDetail(
                **saved.model_dump(), state_change_event=store.state_change_event(conn, saved), promotion_issue=issue
            )
        return ApiReply(data=value, meta=response_meta(response, access.clock, revision=value.revision))

    @router.post("/ops/releases/{release_id}/review")
    def review(
        release_id: UUID,
        body: ReviewRelease,
        request: Request,
        response: Response,
        idempotency_key: Operation,
        org_id: Organization = None,
    ) -> ApiReply[Release]:
        session = access.write(request)
        key_header(request)
        meta = response_meta(response, access.clock)
        value = service.review(
            session,
            organization_selection(request, org_id),
            release_id,
            body,
            idempotency_key,
            meta.request_id,
        )
        meta.revision = value.revision
        return ApiReply(data=value, meta=meta)

    def schedule(
        request: Request,
        response: Response,
        org_id: UUID | None,
        release_id: UUID,
        body: Promote | Rollback,
        key: UUID,
    ) -> ApiReply[DeploymentOperation]:
        session = access.write(request)
        key_header(request)
        meta = response_meta(response, access.clock)
        item = service.schedule(
            session, organization_selection(request, org_id), release_id, body, key, meta.request_id
        )
        meta.operation_id = str(item.deployment_operation_id)
        return ApiReply(data=item, meta=meta)

    @router.post("/ops/releases/{release_id}/promote", status_code=202)
    def promote(
        release_id: UUID,
        body: Promote,
        request: Request,
        response: Response,
        idempotency_key: Operation,
        org_id: Organization = None,
    ) -> ApiReply[DeploymentOperation]:
        return schedule(request, response, org_id, release_id, body, idempotency_key)

    @router.post("/ops/releases/{release_id}/rollback", status_code=202)
    def rollback(
        release_id: UUID,
        body: Rollback,
        request: Request,
        response: Response,
        idempotency_key: Operation,
        org_id: Organization = None,
    ) -> ApiReply[DeploymentOperation]:
        return schedule(request, response, org_id, release_id, body, idempotency_key)

    @router.get("/ops/deployment-operations/{operation_id}")
    def operation(
        operation_id: UUID,
        request: Request,
        response: Response,
        org_id: Organization = None,
    ) -> ApiReply[DeploymentOperation]:
        session = access.session(request)
        with transaction(access.settings) as conn:
            principal = require(conn, access, session, organization_selection(request, org_id), "ops.releases.read")
            _, value = store.operation(conn, principal.org_id, operation_id)
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    @router.post("/ops/deployment-operations/{operation_id}/reconcile")
    def reconcile(
        operation_id: UUID,
        request: Request,
        response: Response,
        org_id: Organization = None,
    ) -> ApiReply[DeploymentOperation]:
        session = access.write(request)
        meta = response_meta(response, access.clock)
        value = service.reconcile(session, organization_selection(request, org_id), operation_id, meta.request_id)
        return ApiReply(data=value, meta=meta)

    return service
