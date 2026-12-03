from math import isfinite
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.organizations.access import organization_selection
from shenban.product.recordings.access import RecordingMediaAccess
from shenban.product.responses import ApiReply, response_meta
from shenban.product.sample_annotations.models import (
    AnnotationRevision,
    ReviewAnnotation,
    SampleDetail,
    SampleSummary,
    SaveAnnotation,
    invalid,
)
from shenban.product.sample_annotations.service import SampleAnnotations

Organization = Annotated[UUID | None, Header(alias="X-Organization-ID")]
Operation = Annotated[UUID, Header(alias="Idempotency-Key")]


def before_cursor(value: str | None) -> tuple[float, UUID] | None:
    if value is None:
        return None
    try:
        instant, identifier = value.split(":")
        timestamp = float(instant)
        if not isfinite(timestamp):
            raise ValueError
        return timestamp, UUID(identifier)
    except ValueError:
        raise invalid("cursor", "样本列表游标无效，请重新读取列表") from None


def require_unique_key(request: Request) -> None:
    if len(request.headers.getlist("idempotency-key")) != 1:
        raise invalid("Idempotency-Key", "请提供唯一的标注操作编号")


def mount_sample_annotations(
    router: APIRouter, access: ProductAccess, media: RecordingMediaAccess | None = None
) -> SampleAnnotations:
    service = SampleAnnotations(access, media if media is not None else RecordingMediaAccess(access))

    @router.get("/children/{child_id}/samples")
    def list_samples(
        child_id: UUID,
        request: Request,
        response: Response,
        org_id: Organization = None,
        assessment_id: Annotated[UUID | None, Query(alias="assessmentId")] = None,
        status: Literal["submitted"] | None = None,
        cursor: Annotated[str | None, Query(max_length=100)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> ApiReply[tuple[SampleSummary, ...]]:
        session = access.session(request)
        for field in ("assessmentId", "status", "cursor", "limit"):
            if len(request.query_params.getlist(field)) > 1:
                raise invalid(field, "一次请求只能指定一个查询值")
        page = service.list(
            session,
            organization_selection(request, org_id),
            child_id,
            assessment_id=assessment_id,
            submitted=status == "submitted",
            before=before_cursor(cursor),
            limit=limit,
        )
        meta = response_meta(response, access.clock)
        meta.next_cursor, meta.has_more = page.next_cursor, page.next_cursor is not None
        return ApiReply(data=page.samples, meta=meta)

    @router.get("/samples/{sample_id}")
    def read_sample(
        sample_id: UUID, request: Request, response: Response, org_id: Organization = None
    ) -> ApiReply[SampleDetail]:
        session = access.session(request)
        data = service.read(session, organization_selection(request, org_id), sample_id)
        return ApiReply(data=data, meta=response_meta(response, access.clock, revision=data.current_revision))

    @router.post("/samples/{sample_id}/annotations", status_code=201)
    def save_annotation(
        sample_id: UUID,
        body: SaveAnnotation,
        request: Request,
        response: Response,
        idempotency_key: Operation,
        org_id: Organization = None,
    ) -> ApiReply[AnnotationRevision]:
        session = access.write(request)
        require_unique_key(request)
        meta = response_meta(response, access.clock)
        data = service.save(
            session, organization_selection(request, org_id), sample_id, body, idempotency_key, meta.request_id
        )
        meta.revision, meta.operation_id = data.revision, str(idempotency_key)
        return ApiReply(data=data, meta=meta)

    @router.post("/annotations/{annotation_id}/review")
    def review_annotation(
        annotation_id: UUID,
        body: ReviewAnnotation,
        request: Request,
        response: Response,
        idempotency_key: Operation,
        org_id: Organization = None,
    ) -> ApiReply[AnnotationRevision]:
        session = access.write(request)
        require_unique_key(request)
        meta = response_meta(response, access.clock)
        data = service.review(
            session, organization_selection(request, org_id), annotation_id, body, idempotency_key, meta.request_id
        )
        meta.revision, meta.operation_id = data.revision, str(idempotency_key)
        return ApiReply(data=data, meta=meta)

    return service
