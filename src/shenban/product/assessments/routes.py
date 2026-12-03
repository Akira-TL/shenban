from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.assessment_scales.models import ScaleOption
from shenban.product.assessments.completion import (
    COMPLETION_SCHEMA,
    AssessmentCompletionReceipt,
    CompleteAssessment,
    complete_assessment,
)
from shenban.product.assessments.models import (
    AnswerInput,
    AnswerSaved,
    Assessment,
    AssessmentDetail,
    AssessmentStatus,
    CreateAssessment,
    TransitionAssessment,
    invalid,
)
from shenban.product.assessments.service import Assessments
from shenban.product.database import connect
from shenban.product.organizations.access import organization_selection
from shenban.product.responses import ApiReply, response_meta

Organization = Annotated[UUID | None, Header(alias="X-Organization-ID")]
Operation = Annotated[UUID, Header(alias="Idempotency-Key")]
Child = Annotated[UUID, Query(alias="childId")]


def organization(request: Request, selected: UUID | None) -> UUID:
    org_id = organization_selection(request, selected)
    if org_id is None:
        raise invalid("X-Organization-ID", "请选择本次评估的机构")
    return UUID(org_id)


def unique_query(request: Request, *fields: str) -> None:
    for field in fields:
        if len(request.query_params.getlist(field)) > 1:
            raise invalid(field, "同一查询字段只能提供一次")


def unique_operation(request: Request) -> None:
    if len(request.headers.getlist("idempotency-key")) != 1:
        raise invalid("Idempotency-Key", "请提供唯一的评估操作编号")


def mount_assessments(router: APIRouter, access: ProductAccess) -> None:
    service = Assessments(access)
    with connect(access.settings) as connection:
        connection.executescript(COMPLETION_SCHEMA)
    routes = APIRouter(prefix="/assessments")

    @routes.get("")
    def list_assessments(
        child_id: Child,
        request: Request,
        response: Response,
        status: AssessmentStatus | None = None,
        cursor: Annotated[str | None, Query(min_length=1, max_length=1024)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        org_id: Organization = None,
    ) -> ApiReply[tuple[Assessment, ...]]:
        session = access.session(request)
        unique_query(request, "childId", "status", "cursor", "limit")
        result = service.list(session, organization(request, org_id), child_id, status, cursor, limit)
        meta = response_meta(response, access.clock)
        meta.next_cursor, meta.has_more = result.next_cursor, result.next_cursor is not None
        return ApiReply(data=result.records, meta=meta)

    @routes.post("", status_code=201)
    def create_assessment(
        body: CreateAssessment,
        request: Request,
        response: Response,
        idempotency_key: Operation,
        org_id: Organization = None,
    ) -> ApiReply[Assessment]:
        session = access.write(request)
        unique_operation(request)
        meta = response_meta(response, access.clock)
        result = service.create(session, organization(request, org_id), body, idempotency_key, meta.request_id)
        meta.operation_id, meta.revision, meta.server_time = str(idempotency_key), result.revision, access.clock()
        return ApiReply(data=result, meta=meta)

    @routes.get("/scales")
    def assessment_scales(
        child_id: Child,
        request: Request,
        response: Response,
        org_id: Organization = None,
    ) -> ApiReply[tuple[ScaleOption, ...]]:
        session = access.session(request)
        unique_query(request, "childId")
        result = service.scales(session, organization(request, org_id), child_id)
        return ApiReply(data=result, meta=response_meta(response, access.clock))

    @routes.get("/{assessment_id}")
    def assessment(
        assessment_id: UUID,
        request: Request,
        response: Response,
        org_id: Organization = None,
    ) -> ApiReply[AssessmentDetail]:
        result = service.read(access.session(request), organization(request, org_id), assessment_id)
        return ApiReply(data=result, meta=response_meta(response, access.clock, revision=result.assessment.revision))

    @routes.post("/{assessment_id}/transition")
    def transition_assessment(
        assessment_id: UUID,
        body: TransitionAssessment,
        request: Request,
        response: Response,
        idempotency_key: Operation,
        org_id: Organization = None,
    ) -> ApiReply[Assessment]:
        session = access.write(request)
        unique_operation(request)
        meta = response_meta(response, access.clock)
        result = service.transition(
            session, organization(request, org_id), assessment_id, body, idempotency_key, meta.request_id
        )
        meta.operation_id, meta.revision, meta.server_time = str(idempotency_key), result.revision, access.clock()
        return ApiReply(data=result, meta=meta)

    @routes.put("/{assessment_id}/answers/{question_id}")
    def assessment_answer(
        assessment_id: UUID,
        question_id: UUID,
        body: AnswerInput,
        request: Request,
        response: Response,
        idempotency_key: Operation,
        org_id: Organization = None,
    ) -> ApiReply[AnswerSaved]:
        session = access.write(request)
        unique_operation(request)
        meta = response_meta(response, access.clock)
        result = service.save_answer(
            session, organization(request, org_id), assessment_id, question_id, body, idempotency_key, meta.request_id
        )
        meta.operation_id = str(idempotency_key)
        meta.revision = result.assessment_revision
        meta.server_time = access.clock()
        return ApiReply(data=result, meta=meta)

    @routes.post("/{assessment_id}/complete")
    def complete(
        assessment_id: UUID,
        body: CompleteAssessment,
        request: Request,
        response: Response,
        idempotency_key: Operation,
        org_id: Organization = None,
    ) -> ApiReply[AssessmentCompletionReceipt]:
        session = access.write(request)
        unique_operation(request)
        meta = response_meta(response, access.clock)
        result = complete_assessment(
            service, session, organization(request, org_id), assessment_id, body, idempotency_key, meta.request_id
        )
        meta.operation_id = str(idempotency_key)
        meta.revision = result.assessment_revision
        meta.server_time = access.clock()
        return ApiReply(data=result, meta=meta)

    router.include_router(routes)
