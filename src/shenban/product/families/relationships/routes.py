from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.families.members.models import FamilyMember
from shenban.product.families.relationships.models import FamilyRelationshipOperation, RevokeFamilyRelationship
from shenban.product.families.relationships.service import FamilyRelationships
from shenban.product.responses import ApiReply, response_meta


def mount_family_relationships(router: APIRouter, access: ProductAccess) -> None:
    service = FamilyRelationships(access)

    @router.post("/children/{child_id}/guardian-relationships/{relationship_id}/revoke")
    def revoke(
        child_id: UUID,
        relationship_id: UUID,
        body: RevokeFamilyRelationship,
        request: Request,
        response: Response,
        idempotency_key: Annotated[str | None, Header()] = None,
    ) -> ApiReply[FamilyMember]:
        session = access.write(request)
        meta = response_meta(response, access.clock)
        operation = service.revoke(session, str(child_id), str(relationship_id), body, idempotency_key, meta.request_id)
        meta.operation_id, meta.revision = operation.operation_id, operation.result.revision
        meta.server_time = access.clock()
        return ApiReply(data=operation.result, meta=meta)

    @router.get("/children/{child_id}/family-relationship-operations/{operation_id}")
    def operation(
        child_id: UUID, operation_id: UUID, request: Request, response: Response
    ) -> ApiReply[FamilyRelationshipOperation]:
        value = service.operation(access.session(request), str(child_id), str(operation_id))
        meta = response_meta(response, access.clock, revision=value.result.revision)
        meta.operation_id = value.operation_id
        return ApiReply(data=value, meta=meta)
