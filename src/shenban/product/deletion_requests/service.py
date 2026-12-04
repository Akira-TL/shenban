import json
from uuid import UUID, uuid4

from shenban.product.access import ProductAccess
from shenban.product.deletion_requests import adaptations, repository, targets, voice, whole_child
from shenban.product.deletion_requests.inventory import impact_summary, voice_plan
from shenban.product.deletion_requests.models import DeletionReceipt, DeletionSubject, SubmitDeletion
from shenban.product.deletion_requests.proofs import binding, consume, scope_for, verify_scope
from shenban.product.devices.media.erasure import cancel_reserved_playbacks
from shenban.product.errors import ProductError
from shenban.product.expression_exports.repository import invalidate_deletion_exports
from shenban.product.expression_sessions.repository import transaction
from shenban.product.grants.ownership import PRIMARY_CHILDREN, primary_parameters, require_owner
from shenban.product.identity.models import ActiveSession
from shenban.product.identity.store import secret_digest
from shenban.product.personal_voice import deletion as voice_erasure
from shenban.product.recovery.ledger import deletion_transaction, remember


def subjects(access: ProductAccess, session: ActiveSession) -> tuple[DeletionSubject, ...]:
    with transaction(access.settings) as connection:
        now = access.clock()
        identity = access.identities.current_identity(connection, session, now)
        parameters = primary_parameters(access.settings, identity, now, include_archived=True)
        rows = connection.execute(
            "SELECT c.child_id,c.nickname,CASE "
            "WHEN EXISTS (SELECT 1 FROM product_data_deletion_children d "
            "WHERE d.child_id=c.child_id AND d.disposed_at IS NOT NULL) THEN 'erased' "
            "WHEN EXISTS (SELECT 1 FROM product_data_deletion_children d WHERE d.child_id=c.child_id) THEN 'erasing' "
            "WHEN c.status='archived' OR g.archived_at IS NOT NULL THEN 'archived' ELSE 'active' END AS state "
            + PRIMARY_CHILDREN
            + " ORDER BY state,c.created_at,c.child_id",
            parameters,
        )
        return tuple(
            DeletionSubject(
                child_id=child,
                nickname=(
                    "正在处置的儿童档案" if state == "erasing" else "已删除儿童档案" if state == "erased" else nickname
                ),
                state=state,
            )
            for child, nickname, state in rows
        )


def submit(
    access: ProductAccess, session: ActiveSession, body: SubmitDeletion, key: UUID, request_id: str
) -> DeletionReceipt:
    scope = scope_for(body)
    child_id = str(scope.child_id)
    fingerprint = secret_digest(json.dumps((scope.model_dump(mode="json"), body.reason, body.guardian_proof_ref)))
    job_id = str(uuid4())
    with deletion_transaction(access.settings) as connection:
        now = access.clock()
        owner = require_owner(
            connection, access.settings, access.identities, session, child_id, now, include_archived=True
        )
        actor = owner.identity.user_id
        earlier = repository.operation(connection, actor, key)
        if earlier is not None:
            if earlier["request_digest"] != fingerprint:
                raise ProductError(409, "IDEMPOTENCY_MISMATCH", "此操作标识已用于不同的删除申请")
            repository.require_request_owner(earlier, owner)
            return repository.receipt(connection, earlier)
        whole_child.require_open(connection, child_id)
        approval = verify_scope(access, owner, scope, now)
        voices = voice_plan(connection, scope)
        if any(target.authority.data_origin != owner.data_origin for target in voices.targets):
            raise ProductError(409, "DELETION_TARGET_CHANGED", "待处置声线与儿童资料来源不一致")
        digest = binding(connection, owner, session, scope, voices, approval=approval)
        consume(connection, body.guardian_proof_ref, digest, now)
        pending = connection.execute(
            "SELECT 1 FROM product_data_deletion_jobs WHERE child_id=? AND status IN ('queued','running','failed')",
            (child_id,),
        ).fetchone()
        if pending is not None:
            raise ProductError(409, "DELETION_REQUEST_PENDING", "这位儿童已有待处置的删除申请")
        summary = impact_summary(connection, scope, voices=voices)
        connection.execute("PRAGMA secure_delete=ON")
        removed_reuses = 0
        if voices.reuse_ids:
            erased = voice.erase_reuses(connection, scope.child_id, voices.reuse_ids, now)
            removed_reuses = erased.removed
            if removed_reuses != len(voices.reuse_ids):
                raise ProductError(409, "DELETION_TARGET_CHANGED", "待处置声线复用关联已变化，请重新核对范围")
            voices = voices.model_copy(update={"reuse_erasure": erased})
        stored_scope = scope.model_copy(update={"voice_plan": voices}) if scope.includes_voices else scope
        connection.execute(
            "INSERT INTO product_data_deletion_jobs (job_id,child_id,actor_id,identity_provider,identity_subject,"
            "relationship_id,relationship_revision,operation_id,request_digest,scope_json,impact_json,status,revision,"
            "created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,'queued',1,?,?)",
            (
                job_id,
                child_id,
                actor,
                owner.identity.identity_provider,
                owner.identity.identity_subject,
                owner.relationship_id,
                owner.relationship_revision,
                str(key),
                fingerprint,
                stored_scope.model_dump_json(),
                summary.model_dump_json(),
                now.timestamp(),
                now.timestamp(),
            ),
        )
        if approval is not None:
            connection.execute(
                "INSERT INTO product_data_deletion_policy_bindings (job_id,approval_ref,policy_revision) "
                "VALUES (?,?,?)",
                (job_id, str(approval.approval_ref), approval.policy_revision),
            )
        models = adaptations.register(connection, scope, job_id) if scope.includes_models else 0
        registered = targets.register(connection, scope, job_id)
        voice_erasure.register(connection, job_id, scope.child_id, voices.targets, now)
        cancel_reserved_playbacks(connection, job_id)
        if scope.whole_child:
            whole_child.register(connection, scope, job_id, now)
        elif not (registered or models or voices.targets or removed_reuses):
            raise ProductError(409, "DELETION_SCOPE_EMPTY", "当前范围内已没有可处置的资料")
        if scope.includes_models or scope.includes_voice_samples:
            targets.restrict_media(connection, job_id, child_id, now)
        if models:
            adaptations.restrict(connection, job_id, child_id, now)
        expired = invalidate_deletion_exports(connection, scope.child_id, job_id, now)
        connection.execute(
            "UPDATE product_data_deletion_jobs SET invalidated_exports=? WHERE job_id=?", (len(expired), job_id)
        )
        saved = repository.by_id(connection, job_id)
        if saved is None:
            raise repository.missing()
        result = repository.receipt(connection, saved)
        repository.audit(connection, result.job, actor, request_id, "queued")
        remember(connection, job_id, expired)
        return result


def read(access: ProductAccess, session: ActiveSession, job_id: UUID) -> DeletionReceipt:
    with transaction(access.settings) as connection:
        row = repository.by_id(connection, str(job_id))
        if row is None or row["actor_id"] != session.identity.user_id:
            raise repository.missing()
        owner = require_owner(
            connection,
            access.settings,
            access.identities,
            session,
            row["child_id"],
            access.clock(),
            include_archived=True,
        )
        repository.require_request_owner(row, owner)
        return repository.receipt(connection, row)


def read_operation(access: ProductAccess, session: ActiveSession, child_id: UUID, key: UUID) -> DeletionReceipt:
    with transaction(access.settings) as connection:
        owner = require_owner(
            connection,
            access.settings,
            access.identities,
            session,
            str(child_id),
            access.clock(),
            include_archived=True,
        )
        row = repository.operation(connection, owner.identity.user_id, key)
        if row is None or row["child_id"] != str(child_id):
            raise repository.missing()
        repository.require_request_owner(row, owner)
        return repository.receipt(connection, row)


def read_latest(access: ProductAccess, session: ActiveSession, child_id: UUID) -> DeletionReceipt | None:
    with transaction(access.settings) as connection:
        owner = require_owner(
            connection,
            access.settings,
            access.identities,
            session,
            str(child_id),
            access.clock(),
            include_archived=True,
        )
        row = repository.latest(connection, owner)
        return repository.receipt(connection, row) if row is not None else None
