from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.observations.models import (
    FamilyObservation,
    ObservationEdit,
    ObservationFilter,
    ObservationInput,
    ObservationMeta,
    ObservationPage,
    Week,
    invalid_field,
)
from shenban.product.observations.service import Observations
from shenban.product.responses import ApiReply, response_meta

OBSERVATIONS = "/children/{child_id}/observations"
OBSERVATION = OBSERVATIONS + "/{observation_id}"
OperationKey = Annotated[UUID, Header(alias="Idempotency-Key")]


def require_operation_key(request: Request) -> None:
    if len(request.headers.getlist("idempotency-key")) != 1:
        raise invalid_field("Idempotency-Key", "请提供唯一的家庭观察操作编号")


def mount_observations(router: APIRouter, access: ProductAccess) -> None:
    service = Observations(access)

    @router.get(OBSERVATIONS)
    def observations(
        child_id: UUID,
        request: Request,
        response: Response,
        start: date | None = None,
        end: date | None = None,
        week: Week | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query(min_length=1, max_length=1024)] = None,
    ) -> ObservationPage:
        session = access.session(request)
        for field, parsed in (("start", start), ("end", end), ("week", week), ("limit", limit), ("cursor", cursor)):
            values = request.query_params.getlist(field)
            if len(values) > 1:
                raise invalid_field(field, "同一查询字段只能提供一次")
            if isinstance(parsed, date) and values != [parsed.isoformat()]:
                raise invalid_field(field, "日期须使用 YYYY-MM-DD 格式")
        filters = ObservationFilter(start=start, end=end, week=week, limit=limit, cursor=cursor)
        listed = service.list(session, child_id, filters)
        meta = response_meta(response, lambda: listed.family.now)
        return ObservationPage(
            data=listed.observations,
            meta=ObservationMeta(
                request_id=meta.request_id,
                server_time=meta.server_time,
                today=listed.family.today,
                timezone=listed.family.timezone,
                period=listed.period,
                next_cursor=listed.next_cursor,
                has_more=listed.next_cursor is not None,
            ),
        )

    @router.post(OBSERVATIONS, status_code=201)
    def create_observation(
        child_id: UUID,
        body: ObservationInput,
        request: Request,
        response: Response,
        idempotency_key: OperationKey,
    ) -> ApiReply[FamilyObservation]:
        session = access.write(request)
        require_operation_key(request)
        meta = response_meta(response, access.clock)
        result = service.create(session, child_id, body, idempotency_key, meta.request_id)
        meta.operation_id, meta.revision = str(idempotency_key), result.revision
        return ApiReply(data=result, meta=meta)

    @router.get(OBSERVATION)
    def observation(
        child_id: UUID,
        observation_id: UUID,
        request: Request,
        response: Response,
    ) -> ApiReply[FamilyObservation]:
        result = service.read(access.session(request), child_id, observation_id)
        return ApiReply(data=result, meta=response_meta(response, access.clock, revision=result.revision))

    @router.patch(OBSERVATION)
    def edit_observation(
        child_id: UUID,
        observation_id: UUID,
        body: ObservationEdit,
        request: Request,
        response: Response,
        idempotency_key: OperationKey,
    ) -> ApiReply[FamilyObservation]:
        session = access.write(request)
        require_operation_key(request)
        meta = response_meta(response, access.clock)
        result = service.edit(session, child_id, observation_id, body, idempotency_key, meta.request_id)
        meta.operation_id, meta.revision = str(idempotency_key), result.revision
        return ApiReply(data=result, meta=meta)
