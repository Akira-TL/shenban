from uuid import UUID, uuid4

from fastapi import APIRouter, Request, Response

from shenban.product.access import ProductAccess
from shenban.product.audit_schema import AuditDiff
from shenban.product.child_workspace.access import guardian_authority, require_activity_authority
from shenban.product.deletion_requests.whole_child import require_open
from shenban.product.grants.ownership import require_owner
from shenban.product.responses import ApiReply, response_meta
from shenban.product.training_practice.limits import TrainingLimit, TrainingLimitWrite, read_limit, save_limit
from shenban.product.training_practice.store import transaction


def mount_training_limits(router: APIRouter, access: ProductAccess) -> None:
    @router.get("/children/{child_id}/training-limit")
    def get_training_limit(child_id: UUID, request: Request, response: Response) -> ApiReply[TrainingLimit]:
        session = access.session(request)
        with transaction(access.settings) as connection:
            require_activity_authority(
                connection, access.settings, access.identities, session, str(child_id), access.clock()
            )
            require_open(connection, str(child_id))
            result = read_limit(connection, child_id)
        meta = response_meta(response, access.clock, revision=result.revision)
        return ApiReply(data=result, meta=meta)

    @router.put("/children/{child_id}/training-limit")
    def put_training_limit(
        child_id: UUID, body: TrainingLimitWrite, request: Request, response: Response
    ) -> ApiReply[TrainingLimit]:
        session = access.write(request)
        child = str(child_id)
        meta = response_meta(response, access.clock)
        with transaction(access.settings, write=True) as connection:
            now = access.clock()
            owner = require_owner(connection, access.settings, access.identities, session, child, now)
            guardian = owner.identity
            guardian_authority(connection, access.settings, guardian, child, guardian.user_id, now)
            require_open(connection, child)
            result = save_limit(connection, child_id, body)
            if result.revision != body.expected_revision:
                diff = AuditDiff(fields=("maxMinutes",), revision=result.revision)
                connection.execute(
                    "INSERT INTO product_audit_events (audit_id,actor_id,child_id,resource_type,resource_id,"
                    "action,diff,purpose,request_id,server_time,result) "
                    "VALUES (?,?,?,'training_limit',?,'training_limit.updated',?,'service',?,?,'success')",
                    (
                        str(uuid4()),
                        guardian.user_id,
                        child,
                        child,
                        diff.model_dump_json(),
                        meta.request_id,
                        now.timestamp(),
                    ),
                )
        meta.revision = result.revision
        meta.server_time = access.clock()
        return ApiReply(data=result, meta=meta)
