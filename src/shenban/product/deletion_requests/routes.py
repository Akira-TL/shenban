from fastapi import APIRouter, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.deletion_requests.inventory import impact_summary
from shenban.product.deletion_requests.models import DeletionPreview, PreviewRequest
from shenban.product.expression_sessions.repository import transaction
from shenban.product.grants.ownership import require_owner
from shenban.product.responses import ApiReply, response_meta


def mount_deletion_requests(router: APIRouter, access: ProductAccess) -> None:
    @router.post("/deletion-requests/preview")
    def preview(body: PreviewRequest, request: Request, response: Response) -> ApiReply[DeletionPreview]:
        session = access.write(request)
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
            summary = impact_summary(connection, body)
        return ApiReply(
            data=DeletionPreview(child_id=body.child_id, resource_types=body.resource_types, impact_summary=summary),
            meta=response_meta(response, access.clock),
        )
