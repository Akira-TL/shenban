from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.analysis.models import ChildAnalysis
from shenban.product.analysis.service import AnalysisService
from shenban.product.overview.service import window_error
from shenban.product.responses import ApiReply, response_meta


def mount_analysis(router: APIRouter, access: ProductAccess) -> None:
    service = AnalysisService(access)

    @router.get("/children/{child_id}/analysis")
    def analysis(
        child_id: UUID,
        request: Request,
        response: Response,
        start: date | None = None,
        end: date | None = None,
        analysis_version: Annotated[str | None, Query(alias="analysisVersion", max_length=64)] = None,
    ) -> ApiReply[ChildAnalysis]:
        session = access.session(request)
        for field, parsed in (("start", start), ("end", end), ("analysisVersion", analysis_version)):
            values = request.query_params.getlist(field)
            if len(values) > 1:
                raise window_error(field, "同一查询字段只能提供一次")
            if isinstance(parsed, date) and values != [parsed.isoformat()]:
                raise window_error(field, "日期须使用 YYYY-MM-DD 格式")
        result = service.read(session, child_id, start, end, analysis_version)
        return ApiReply(data=result, meta=response_meta(response, lambda: result.updated_at))
