import hashlib
from uuid import UUID

from shenban.product.collections.samples import repository
from shenban.product.collections.samples.authority import attached_source, authorized_collection, missing
from shenban.product.collections.samples.links import active_samples
from shenban.product.collections.samples.models import Confirmation, ConfirmSample
from shenban.product.collections.samples.service import Samples, item_must_be_in_plan, mismatch
from shenban.product.errors import ProductError
from shenban.product.expression_sessions.repository import transaction
from shenban.product.identity.models import ActiveSession
from shenban.product.recording_uploads.models import UploadBinding
from shenban.product.recordings.files import open_recording


def confirm(
    service: Samples, session: ActiveSession, identifier: UUID, body: ConfirmSample, key: UUID, request_id: str
) -> Confirmation:
    access = service.access
    digest = hashlib.sha256(f"{identifier}/{body.model_dump_json()}".encode()).hexdigest()
    with transaction(access.settings, write=True) as connection:
        row = repository.sample_row(connection, identifier)
        if row is None:
            raise missing()
        now = access.clock()
        batch_id = UUID(row["collection_id"])
        scope, batch = authorized_collection(connection, access, session, batch_id, now)
        plan = service.allowed_plan(connection, session, scope, batch)
        service.policies.require(connection, plan, now)
        sample = repository.view(row)
        item_must_be_in_plan(plan, sample.item_id)
        if sample.status != "accepted":
            raise ProductError(409, "STATE_TRANSITION_INVALID", "仅可确认已通过质量检查的录音。")
        binding = UploadBinding.model_validate_json(row["authority_json"])
        source = attached_source(connection, binding, sample.recording_id, now, revision=row["recording_revision"])
        open_recording(access.settings, source).close()
        actor = scope.workspace.activity.actor_id
        if repository.removal_operation(connection, actor, key) is not None:
            raise mismatch()
        previous = repository.operation(connection, actor, key)
        if previous is not None:
            if previous.action != "confirm" or previous.digest != digest or previous.sample_id != identifier:
                raise mismatch()
            if previous.confirmation is None:
                raise missing()
            return previous.confirmation
        if sample.revision != body.expected_revision:
            raise ProductError(
                409,
                "REVISION_CONFLICT",
                "这段样本已经变化，请重新核对。",
                current_revision=sample.revision,
            )
        selected = active_samples(connection, batch_id, now)
        prior = selected.get(sample.item_id)
        if prior == identifier and body.replaces_sample_id is None:
            response = Confirmation(
                sample=sample.model_copy(update={"confirmed": True}),
                confirmed_count=len(selected),
                collection_revision=batch.revision,
            )
        else:
            if prior != body.replaces_sample_id or prior == identifier:
                raise ProductError(409, "REVISION_CONFLICT", "这道题的有效样本已经变化，请重新核对。")
            selected[sample.item_id] = identifier
            connection.execute(
                "INSERT INTO product_collection_confirmed_items (collection_id,item_id,sample_id) VALUES (?,?,?) "
                "ON CONFLICT(collection_id,item_id) DO UPDATE SET sample_id=excluded.sample_id",
                (str(batch_id), str(sample.item_id), str(identifier)),
            )
            connection.execute(
                "UPDATE product_collections SET revision=revision+1,updated_at=? WHERE collection_id=?",
                (now.timestamp(), str(batch_id)),
            )
            if prior is not None:
                connection.execute(
                    "UPDATE product_collection_samples SET revision=revision+1,updated_at=? WHERE sample_id=?",
                    (now.timestamp(), str(prior)),
                )
            connection.execute(
                "UPDATE product_collection_samples SET revision=revision+1,updated_at=? WHERE sample_id=?",
                (now.timestamp(), str(identifier)),
            )
            sample = sample.model_copy(update={"confirmed": True, "revision": sample.revision + 1, "updated_at": now})
            repository.audit(connection, sample, actor, "confirmed", request_id)
            response = Confirmation(
                sample=sample,
                confirmed_count=len(selected),
                collection_revision=batch.revision + 1,
            )
        repository.remember(connection, actor, key, repository.Operation("confirm", digest, identifier, response))
        return response
