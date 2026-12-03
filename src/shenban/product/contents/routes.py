from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.contents.catalog import ContentCatalog
from shenban.product.contents.models import ContentDetail, ContentType, ContentVersion, Label, Locale
from shenban.product.contents.paging import Filters
from shenban.product.errors import ProductError
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import expired
from shenban.product.responses import ApiReply, response_meta


def mount_contents(router: APIRouter, access: ProductAccess) -> None:
    catalog = ContentCatalog(access.settings, access.clock)

    def require_reader(request: Request, original: ActiveSession) -> None:
        current = access.session(request)
        if (current.session_id, current.identity.identity_provider, current.identity.identity_subject) != (
            original.session_id,
            original.identity.identity_provider,
            original.identity.identity_subject,
        ):
            raise expired()

    @router.get("/contents")
    def contents(
        request: Request,
        response: Response,
        type: ContentType,
        locale: Locale,
        category: Label | None = None,
        age_band: Annotated[Label | None, Query(alias="ageBand")] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query(max_length=2048)] = None,
    ) -> ApiReply[tuple[ContentVersion, ...]]:
        session = access.session(request)
        if any(
            key not in ("type", "locale", "category", "ageBand", "limit", "cursor")
            or len(request.query_params.getlist(key)) != 1
            for key in request.query_params
        ):
            raise ProductError(422, "VALIDATION_FAILED", "请为每项目录筛选提供唯一的受支持参数")
        filters = Filters(type=type, locale=locale.lower(), category=category, age_band=age_band)
        page = catalog.page(session, filters, limit, cursor)
        require_reader(request, session)
        meta = response_meta(response, access.clock)
        meta.next_cursor, meta.has_more = page.next_cursor, page.next_cursor is not None
        return ApiReply(data=page.versions, meta=meta)

    @router.get("/contents/{version_id}")
    def detail(version_id: UUID, request: Request, response: Response) -> ApiReply[ContentDetail]:
        session = access.session(request)
        value = catalog.detail(session, version_id)
        require_reader(request, session)
        return ApiReply(data=value, meta=response_meta(response, access.clock, revision=value.version))

    @router.get("/contents/{version_id}/assets/{asset_id}")
    def asset(version_id: UUID, asset_id: UUID, request: Request) -> Response:
        session = access.session(request)
        mime, payload = catalog.asset(session, version_id, asset_id)
        require_reader(request, session)
        response = Response(payload, media_type=mime, headers={"X-Content-Type-Options": "nosniff"})
        response_meta(response, access.clock)
        return response
