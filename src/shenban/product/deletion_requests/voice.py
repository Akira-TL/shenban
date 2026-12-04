import json
import sqlite3
from datetime import datetime
from uuid import UUID, uuid4

from shenban.product.access import ProductAccess
from shenban.product.database import ProductSettings, connect
from shenban.product.deletion_requests import repository, targets
from shenban.product.deletion_requests.inventory import voice_plan
from shenban.product.deletion_requests.models import (
    PreviewRequest,
    VoiceErasureTarget,
    VoiceReuseErasure,
    VoiceReuseOperationKey,
)
from shenban.product.deletion_requests.proofs import local_disposal
from shenban.product.devices.media.erasure import cancel_reserved_playbacks
from shenban.product.errors import ProductError
from shenban.product.grants.ownership import owner_scope
from shenban.product.identity.models import Role
from shenban.product.personal_voice import deletion as voice_erasure
from shenban.product.personal_voice.reuse import store as reuse_store
from shenban.product.recovery.ledger import binding as ledger_binding
from shenban.product.recovery.ledger import deletion_transaction
from shenban.product.report_authority.models import SYNTHETIC_PROVIDER

DISPOSITION_BACKOFF = 30


def require_owner(access: ProductAccess, connection: sqlite3.Connection, row: sqlite3.Row, now: datetime) -> None:
    identity = access.identities.identity(connection, row["actor_id"], now=now)
    owner = owner_scope(connection, access.settings, identity, row["child_id"], now, include_archived=True)
    repository.require_request_owner(row, owner)
    if local_disposal(access, owner):
        return
    if (
        owner.data_origin != "real"
        or identity.status != "active"
        or identity.verified_at is None
        or identity.verified_at > now
        or identity.identity_provider in (SYNTHETIC_PROVIDER, "child_workspace")
        or Role.CHILD in identity.roles
        or access.settings.erasure_ledger_path is None
        or ledger_binding(connection) is None
    ):
        raise ProductError(503, "SERVICE_UNAVAILABLE", "当前正式资料处置环境或原监护权限已变化")
    approved = connection.execute(
        "SELECT 1 FROM product_data_deletion_policy_bindings WHERE job_id=?", (row["job_id"],)
    ).fetchone()
    if approved is None:
        raise ProductError(409, "DELETION_AUTHORITY_MISSING", "没有本次正式资料处置的原审批记录")


def restore_samples(connection: sqlite3.Connection, scope: PreviewRequest, identifier: str, now: datetime) -> None:
    if not scope.includes_voice_samples or scope.voice_plan is None:
        return
    child = str(scope.child_id)
    for sample in scope.voice_plan.sample_ids:
        row = connection.execute(
            "SELECT child_id,purpose,collection_id,attempt_id FROM product_collection_samples WHERE sample_id=?",
            (str(sample),),
        ).fetchone()
        if row is None:
            continue
        if row[:2] != (child, "voice_synthesis"):
            raise voice_erasure.unavailable()
        connection.execute(
            "INSERT OR IGNORE INTO product_data_deletion_samples VALUES (?,?,?,?)",
            (str(sample), identifier, row[2], row[3]),
        )
        bound = connection.execute(
            "SELECT job_id FROM product_data_deletion_samples WHERE sample_id=?",
            (str(sample),),
        ).fetchone()
        if bound is None or bound[0] != identifier:
            raise voice_erasure.unavailable()
    targets.restrict_media(connection, identifier, child, now)


def erase_reuses(
    connection: sqlite3.Connection,
    child_id: UUID,
    reuse_ids: tuple[UUID, ...],
    now: datetime,
    *,
    recorded: VoiceReuseErasure | None = None,
    whole_child: bool = False,
) -> VoiceReuseErasure:
    keys = {(item.actor_id, item.operation_id) for item in recorded.operations} if recorded is not None else set()
    operations_table = "product_voice_reuse_operations"
    reuses_table = "product_voice_sample_reuses"
    tables = tuple(
        table
        for table in (operations_table, reuses_table)
        if (reuse_ids or whole_child or keys) and voice_erasure.has_table(connection, table)
    )
    selected = "reuse_id IN (SELECT value FROM json_each(?))"
    identifiers = json.dumps(tuple(map(str, reuse_ids)))
    child = str(child_id)
    for table in tables:
        if connection.execute(
            f"SELECT 1 FROM {table} WHERE {selected} AND child_id<>? LIMIT 1", (identifiers, child)
        ).fetchone():
            raise ProductError(409, "DELETION_TARGET_CHANGED", "声线复用关联或原操作的儿童归属与处置范围不一致")
    where = f"WHERE child_id=? AND (? OR {selected})"
    parameters = (child, whole_child, identifiers)
    if keys and operations_table in tables:
        linked = (
            f"OR EXISTS (SELECT 1 FROM {reuses_table} r WHERE r.reuse_id=o.reuse_id "
            "AND (r.child_id<>o.child_id OR r.collection_id<>o.collection_id)) "
            if reuses_table in tables
            else ""
        )
        stored_keys = json.dumps(tuple((str(actor), str(operation)) for actor, operation in sorted(keys)))
        outside = connection.execute(
            f"SELECT 1 FROM {operations_table} o JOIN json_each(?) k "
            "ON o.actor_id=json_extract(k.value,'$[0]') AND o.operation_id=json_extract(k.value,'$[1]') "
            "WHERE (o.child_id<>? OR (NOT ? AND o.reuse_id NOT IN (SELECT value FROM json_each(?))) "
            "OR EXISTS (SELECT 1 FROM product_collections c WHERE c.collection_id=o.collection_id "
            "AND c.child_id<>o.child_id) " + linked + ") LIMIT 1",
            (stored_keys, child, whole_child, identifiers),
        ).fetchone()
        if outside is not None:
            raise ProductError(409, "DELETION_TARGET_CHANGED", "清单中的声线复用操作在旧副本中指向处置范围外")
    if operations_table in tables:
        rows = connection.execute(f"SELECT actor_id,operation_id FROM {operations_table} {where}", parameters)
        keys.update((UUID(actor), UUID(operation)) for actor, operation in rows)
    key_pairs = tuple(sorted(keys))
    reuse_store.tombstone_operations(connection, key_pairs)
    if operations_table in tables:
        connection.execute(f"DELETE FROM {operations_table} {where}", parameters)
    removed = (
        connection.execute(f"DELETE FROM {reuses_table} {where} RETURNING collection_id,state", parameters).fetchall()
        if reuses_table in tables
        else []
    )
    collections = sorted({collection for collection, state in removed if state == "active"})
    if collections:
        connection.execute(
            "UPDATE product_collections SET revision=revision+1,updated_at=? "
            "WHERE child_id=? AND collection_id IN (SELECT value FROM json_each(?))",
            (now.timestamp(), child, json.dumps(collections)),
        )
    return VoiceReuseErasure(
        removed=len(removed),
        operations=tuple(
            VoiceReuseOperationKey(actor_id=actor, operation_id=operation) for actor, operation in key_pairs
        ),
    )


def prepare(
    connection: sqlite3.Connection,
    settings: ProductSettings,
    row: sqlite3.Row,
    scope: PreviewRequest,
    now: datetime,
    *,
    restoring: bool,
) -> None:
    if not scope.includes_voices:
        return
    identifier = row["job_id"]
    proofs = voice_erasure.authoritative_receipts(connection, settings, identifier) if restoring else ()
    frozen = scope.voice_plan
    if frozen is None:
        legacy = voice_plan(connection, scope, job_id=identifier)
        known = {target.voice_job_id for target, _ in proofs}
        selected = tuple(target for target in legacy.targets if target.voice_job_id not in known)
        selected += tuple(target for target, _ in proofs)
        reuse_ids = legacy.reuse_ids
    else:
        selected = frozen.targets
        reuse_ids = frozen.reuse_ids
    voice_erasure.register(connection, identifier, scope.child_id, selected, now)
    cancel_reserved_playbacks(connection, identifier)
    erase_reuses(
        connection,
        scope.child_id,
        reuse_ids,
        now,
        recorded=frozen.reuse_erasure if frozen is not None else None,
        whole_child=scope.whole_child,
    )
    for target, proof in proofs:
        if target not in selected:
            raise voice_erasure.unavailable()
        voice_erasure.save_receipt(connection, identifier, target, proof, persist_to_ledger=False)
    if restoring:
        restore_samples(connection, scope, identifier, now)


def reserve(access: ProductAccess, identifier: str) -> tuple[UUID, VoiceErasureTarget] | None:
    with connect(access.settings) as connection:
        connection.execute("PRAGMA secure_delete=ON")
        connection.execute("BEGIN IMMEDIATE")
        row = repository.by_id(connection, identifier)
        if row is None or row["status"] != "queued":
            return None
        scope = PreviewRequest.model_validate_json(row["scope_json"])
        if not scope.includes_voices:
            return None
        now = access.clock()
        require_owner(access, connection, row, now)
        prepare(connection, access.settings, row, scope, now, restoring=False)
        if not voice_erasure.has_table(connection, "product_data_deletion_voices"):
            return None
        due = connection.execute(
            "SELECT voice_job_id,target_json FROM product_data_deletion_voices "
            "WHERE job_id=? AND receipt_json IS NULL AND available_at<=? ORDER BY available_at,voice_job_id LIMIT 1",
            (identifier, now.timestamp()),
        ).fetchone()
        if due is None:
            return None
        connection.execute(
            "UPDATE product_data_deletion_voices SET available_at=? WHERE job_id=? AND voice_job_id=?",
            (now.timestamp() + DISPOSITION_BACKOFF, identifier, due[0]),
        )
        return scope.child_id, VoiceErasureTarget.model_validate_json(due[1])


def gateway_step(access: ProductAccess, identifier: str) -> None:
    task = reserve(access, identifier)
    if task is None:
        return
    child, target = task
    try:
        receipt = voice_erasure.finish_remote(child, target, access.clock)
    except (ProductError, ValueError):
        return
    if receipt is None:
        return
    with deletion_transaction(access.settings) as connection:
        row = repository.by_id(connection, identifier)
        if row is None or row["status"] != "queued" or row["child_id"] != str(child):
            return
        now = access.clock()
        require_owner(access, connection, row, now)
        stored = voice_erasure.save_receipt(
            connection,
            identifier,
            target,
            receipt,
            persist_to_ledger=access.settings.erasure_ledger_path is not None,
        )
        if not stored:
            return
        connection.execute(
            "UPDATE product_data_deletion_jobs SET revision=revision+1,updated_at=? WHERE job_id=?",
            (now.timestamp(), identifier),
        )
        saved = repository.by_id(connection, identifier)
        if saved is None:
            raise repository.missing()
        repository.audit(
            connection,
            repository.receipt(connection, saved).job,
            row["actor_id"],
            str(uuid4()),
            "voice_receipt_confirmed",
        )
