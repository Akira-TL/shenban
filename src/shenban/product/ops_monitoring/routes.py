from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from pydantic import AwareDatetime

from shenban.product.access import ProductAccess
from shenban.product.errors import ProductError
from shenban.product.ops_models.access import (
    Operation,
    Organization,
    invalid,
    key_header,
    require,
    transaction,
)
from shenban.product.ops_models.contracts import Environment
from shenban.product.ops_monitoring import alerts, telemetry
from shenban.product.ops_monitoring.contracts import (
    AlertList,
    AlertQuery,
    AlertStatus,
    AlertView,
    ChangeAlert,
    LogFilter,
    LogsQuery,
    LogsReceipt,
    LogsReply,
    LogStatus,
    MetricsFilter,
    MetricsQuery,
    MetricsReply,
    Service,
)
from shenban.product.ops_monitoring.exports import mount_ops_log_exports
from shenban.product.organizations.access import organization_selection
from shenban.product.responses import ApiReply, response_meta


def validate_window(start: AwareDatetime, end: AwareDatetime, request: Request) -> None:
    if start >= end:
        raise invalid("start", "开始时刻必须早于结束时刻")
    for field in ("start", "end", "environment", "service", "modelVersionId", "requestId", "status", "cursor"):
        if len(request.query_params.getlist(field)) > 1:
            raise invalid(field, "一次只可指定一个查询值")


def mount_ops_monitoring(router: APIRouter, access: ProductAccess) -> None:
    alerts.initialize(access.settings)
    mount_ops_log_exports(router, access)

    @router.get("/ops/metrics")
    def metrics(
        request: Request,
        response: Response,
        filters: Annotated[MetricsFilter, Query()],
        org_id: Organization = None,
    ) -> ApiReply[MetricsReply]:
        session = access.session(request)
        action = "ops.monitoring.read"
        with transaction(access.settings) as conn:
            principal = require(conn, access, session, organization_selection(request, org_id), action)
        validate_window(filters.start, filters.end, request)
        value = telemetry.metrics(
            principal,
            MetricsQuery(
                org_id=principal.org_id,
                actor_id=principal.actor_id,
                filters=filters,
            ),
        )
        with transaction(access.settings) as conn:
            require(conn, access, session, str(principal.org_id), action)
        return ApiReply(data=value, meta=response_meta(response, access.clock))

    @router.get("/ops/alerts")
    def alerts_list(
        request: Request,
        response: Response,
        environment: Environment,
        org_id: Organization = None,
        status: AlertStatus | None = None,
        cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> ApiReply[AlertList]:
        session = access.session(request)
        action = "ops.monitoring.read"
        with transaction(access.settings) as conn:
            principal = require(conn, access, session, organization_selection(request, org_id), action)
        query = AlertQuery(org_id=principal.org_id, actor_id=principal.actor_id, environment=environment)
        try:
            source = telemetry.alerts(principal, query)
        except ProductError as error:
            if error.status != 403:
                raise
            source = None
        with transaction(access.settings, write=True) as conn:
            require(conn, access, session, str(principal.org_id), action)
            published = alerts.ingest_monitoring(conn, principal.org_id, source)
            visible = alerts.list_alerts(conn, principal.org_id, environment, published or frozenset())
        values = tuple(item for item in visible if status is None or item.state == status)
        start = 0
        if cursor is not None:
            start = next((index + 1 for index, item in enumerate(values) if item.observation.alert_id == cursor), 0)
            if not start:
                raise invalid("cursor", "告警清单已变化，请重新读取")
        page = values[start : start + limit]
        meta = response_meta(response, access.clock)
        meta.has_more = start + len(page) < len(values)
        meta.next_cursor = str(page[-1].observation.alert_id) if page and meta.has_more else None
        return ApiReply(
            meta=meta,
            data=AlertList(
                source_status="available" if published is not None else "unavailable",
                alerts=page,
            ),
        )

    @router.patch("/ops/alerts")
    def handle_alert(
        body: ChangeAlert,
        request: Request,
        response: Response,
        idempotency_key: Operation,
        environment: Environment,
        org_id: Organization = None,
    ) -> ApiReply[AlertView]:
        session = access.write(request)
        key_header(request)
        org = organization_selection(request, org_id)
        with transaction(access.settings) as conn:
            principal = require(conn, access, session, org, "ops.alerts.manage")
            local = alerts.is_deployment_alert(conn, principal.org_id, body.alert_id, environment)
        query = AlertQuery(org_id=principal.org_id, actor_id=principal.actor_id, environment=environment)
        source = None if local else telemetry.alerts(principal, query)
        meta = response_meta(response, access.clock)
        with transaction(access.settings, write=True) as conn:
            require(conn, access, session, str(principal.org_id), "ops.alerts.manage")
            published = alerts.ingest_monitoring(conn, principal.org_id, source)
            item = alerts.change(
                conn,
                principal,
                body,
                idempotency_key,
                environment,
                published or frozenset(),
                meta.request_id,
                access.clock(),
            )
        meta.revision = item.revision
        return ApiReply(data=item, meta=meta)

    @router.get("/ops/logs")
    def logs(
        request: Request,
        response: Response,
        environment: Environment,
        start: AwareDatetime,
        end: AwareDatetime,
        request_id: Annotated[UUID | None, Query(alias="requestId")] = None,
        service: Service | None = None,
        status: LogStatus | None = None,
        cursor: UUID | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        org_id: Organization = None,
    ) -> ApiReply[LogsReply]:
        session = access.session(request)
        action = "ops.logs.read"
        with transaction(access.settings) as conn:
            principal = require(conn, access, session, organization_selection(request, org_id), action)
        validate_window(start, end, request)
        filters = LogFilter(
            environment=environment, start=start, end=end, request_id=request_id, service=service, status=status
        )
        meta = response_meta(response, access.clock)
        result: LogsReceipt | None
        try:
            result = telemetry.logs(
                principal,
                LogsQuery(
                    org_id=principal.org_id,
                    actor_id=principal.actor_id,
                    filters=filters,
                    cursor=cursor,
                    limit=limit,
                ),
            )
        except ProductError as error:
            if error.status != 503:
                raise
            result = None
        with transaction(access.settings) as conn:
            require(conn, access, session, str(principal.org_id), action)
        if result is None:
            return ApiReply(data=LogsReply(status="unavailable"), meta=meta)
        meta.next_cursor = str(result.next_cursor) if result.next_cursor is not None else None
        meta.has_more = meta.next_cursor is not None
        return ApiReply(data=LogsReply(status="available", logs=result.logs), meta=meta)
