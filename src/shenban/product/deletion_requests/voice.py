import json
import sqlite3
from datetime import datetime
from uuid import UUID, uuid4

from shenban.product.access import ProductAccess
from shenban.product.database import ProductSettings, connect
from shenban.product.deletion_requests import repository, targets
from shenban.product.deletion_requests.inventory import voice_plan
from shenban.product.deletion_requests.models import PreviewRequest, VoiceErasureTarget
from shenban.product.deletion_requests.proofs import local_disposal
from shenban.product.errors import ProductError
from shenban.product.grants.ownership import owner_scope
from shenban.product.identity.models import Role
from shenban.product.personal_voice import deletion as voice_erasure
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
    if scope.voice_plan is None:
        legacy = voice_plan(connection, scope, job_id=identifier)
        known = {target.voice_job_id for target, _ in proofs}
        selected = tuple(target for target in legacy.targets if target.voice_job_id not in known)
        selected += tuple(target for target, _ in proofs)
        reuse_ids = legacy.reuse_ids
    else:
        selected = scope.voice_plan.targets
        reuse_ids = scope.voice_plan.reuse_ids
    voice_erasure.register(connection, identifier, scope.child_id, selected, now)
    if reuse_ids:
        values = json.dumps(tuple(map(str, reuse_ids)))
        for table in ("product_voice_reuse_operations", "product_voice_sample_reuses"):
            if voice_erasure.has_table(connection, table):
                connection.execute(
                    f"DELETE FROM {table} WHERE child_id=? AND reuse_id IN (SELECT value FROM json_each(?))",
                    (str(scope.child_id), values),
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
