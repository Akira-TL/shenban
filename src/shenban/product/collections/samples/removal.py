import hashlib
from uuid import UUID

from shenban.product.collections.samples import repository
from shenban.product.collections.samples.authority import authorized_collection, inactive, missing
from shenban.product.collections.samples.models import RemoveSample
from shenban.product.collections.samples.service import Samples, mismatch
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.repository import transaction
from shenban.product.identity.models import ActiveSession


def remove(
    service: Samples, session: ActiveSession, identifier: UUID, body: RemoveSample, key: UUID, request_id: str
) -> None:
    access = service.access
    digest = hashlib.sha256(f"{identifier}/{body.model_dump_json()}".encode()).hexdigest()
    with transaction(access.settings, write=True) as connection:
        row = repository.sample_row(connection, identifier, include_removed=True)
        if row is None:
            raise missing()
        now = access.clock()
        scope, collection = authorized_collection(connection, access, session, UUID(row["collection_id"]), now)
        actor = scope.workspace.activity.actor_id
        previous = repository.removal_operation(connection, actor, key)
        if previous is not None:
            if previous != (str(identifier), digest):
                raise mismatch()
            return
        if collection.status != "draft":
            raise inactive()
        if row["removed"]:
            raise missing()
        if repository.operation(connection, actor, key) is not None:
            raise mismatch()
        if row["revision"] != body.expected_revision:
            raise ProductError(
                409,
                "REVISION_CONFLICT",
                "这段样本已经变化，请重新核对。",
                current_revision=row["revision"],
            )
        connection.execute(
            "INSERT INTO product_collection_sample_removals "
            "(sample_id,actor_id,operation_id,request_digest,reason,removed_at) VALUES (?,?,?,?,?,?)",
            (str(identifier), actor, str(key), digest, body.reason, now.timestamp()),
        )
        connection.execute("DELETE FROM product_collection_confirmed_items WHERE sample_id=?", (str(identifier),))
        connection.execute(
            "UPDATE product_collection_samples SET revision=revision+1,updated_at=?,"
            "error_code=CASE WHEN status IN ('queued','running') THEN 'SAMPLE_REMOVED' ELSE error_code END,"
            "status=CASE WHEN status IN ('queued','running') THEN 'failed' ELSE status END,"
            "lease_id=NULL,lease_until=NULL WHERE sample_id=?",
            (now.timestamp(), str(identifier)),
        )
        connection.execute(
            "UPDATE product_collections SET revision=revision+1,updated_at=? WHERE collection_id=?",
            (now.timestamp(), str(collection.collection_id)),
        )
        removed = repository.sample_row(connection, identifier, include_removed=True)
        if removed is None:
            raise missing()
        repository.audit(connection, repository.view(removed), actor, "removed", request_id)
