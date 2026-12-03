from shenban.product.outbox_schema import OUTBOX_SCHEMA

ITEM_FAILED = "batch.item_failed"
INSERT_FAILURE_EVENT = f"""
INSERT INTO product_outbox (event_id,event_type,resource_id,child_id,resource_version,occurred_at,payload_json)
SELECT {{event_id}},'{ITEM_FAILED}',b.batch_id,a.child_id,b.revision,{{occurred_at}},
       json_object('orgId',p.org_id,'batchOperationId',a.operation_id,'itemId',a.item_id,
                   'operationKind',o.kind,'errorCode',{{error_code}})
FROM product_plan_batch_attempts a
JOIN product_plan_batch_operations o USING(operation_id)
JOIN product_plan_batches b USING(batch_id)
JOIN product_plan_batch_previews p USING(preview_hash)
WHERE {{predicate}}
"""
WITHDRAWAL_MATCH = """
a.withdrawal_id=NEW.withdrawal_id AND a.state='withdrawal_requested' AND o.kind='withdraw'
AND o.actor_id=NEW.actor_id AND a.child_id=(
    SELECT child_id FROM product_plan_versions WHERE plan_version_id=NEW.plan_version_id
)
""".strip()
WITHDRAWAL_FAILURE_EVENT = INSERT_FAILURE_EVENT.format(
    event_id="NEW.withdrawal_id",
    occurred_at="NEW.finished_at",
    error_code="NEW.failure_code",
    predicate=WITHDRAWAL_MATCH,
).strip()
WITHDRAWAL_REVISION_UPDATE = f"""
UPDATE product_plan_batches SET revision=revision+1 WHERE batch_id=(
    SELECT o.batch_id FROM product_plan_batch_attempts a
    JOIN product_plan_batch_operations o USING(operation_id)
    WHERE {WITHDRAWAL_MATCH}
);
""".strip()

SCHEMA = (
    OUTBOX_SCHEMA
    + """
CREATE TABLE IF NOT EXISTS product_plan_batch_previews (
    preview_hash TEXT PRIMARY KEY,
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    session_id TEXT NOT NULL,
    org_id TEXT NOT NULL,
    group_id TEXT,
    operation_key TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    template_version_id TEXT NOT NULL REFERENCES product_plan_versions(plan_version_id) ON DELETE CASCADE,
    template_json TEXT NOT NULL,
    effective_at TEXT NOT NULL,
    retry_batch_id TEXT,
    batch_revision INTEGER,
    UNIQUE(actor_id, operation_key)
);
CREATE TABLE IF NOT EXISTS product_plan_batches (
    batch_id TEXT PRIMARY KEY,
    preview_hash TEXT NOT NULL UNIQUE REFERENCES product_plan_batch_previews(preview_hash) ON DELETE CASCADE,
    created_at REAL NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>=1)
);
CREATE TABLE IF NOT EXISTS product_plan_batch_targets (
    preview_hash TEXT NOT NULL REFERENCES product_plan_batch_previews(preview_hash) ON DELETE CASCADE,
    child_id TEXT NOT NULL REFERENCES product_children(child_id) ON DELETE CASCADE,
    item_id TEXT NOT NULL,
    frozen_json TEXT NOT NULL,
    PRIMARY KEY(preview_hash,child_id)
);
CREATE TABLE IF NOT EXISTS product_plan_batch_operations (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    operation_id TEXT NOT NULL UNIQUE,
    batch_id TEXT NOT NULL REFERENCES product_plan_batches(batch_id) ON DELETE CASCADE,
    actor_id TEXT NOT NULL REFERENCES identity_users(user_id),
    kind TEXT NOT NULL CHECK(kind IN ('publish','retry','withdraw')),
    operation_key TEXT NOT NULL,
    request_id TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    effective_at TEXT NOT NULL,
    reason TEXT,
    created_at REAL NOT NULL,
    UNIQUE(actor_id, kind, operation_key)
);
CREATE INDEX IF NOT EXISTS product_plan_batch_operations_batch
ON product_plan_batch_operations(batch_id,sequence);
CREATE TABLE IF NOT EXISTS product_plan_batch_dispatch (
    operation_id TEXT PRIMARY KEY REFERENCES product_plan_batch_operations(operation_id) ON DELETE CASCADE,
    session_id TEXT NOT NULL CHECK(length(session_id)>0),
    next_attempt_at REAL,
    generation INTEGER NOT NULL DEFAULT 0 CHECK(generation>=0),
    failures INTEGER NOT NULL DEFAULT 0 CHECK(failures>=0)
);
CREATE INDEX IF NOT EXISTS product_plan_batch_dispatch_due
ON product_plan_batch_dispatch(next_attempt_at,operation_id) WHERE next_attempt_at IS NOT NULL;
CREATE TABLE IF NOT EXISTS product_plan_batch_attempts (
    operation_id TEXT NOT NULL REFERENCES product_plan_batch_operations(operation_id) ON DELETE CASCADE,
    child_id TEXT NOT NULL REFERENCES product_children(child_id) ON DELETE CASCADE,
    item_id TEXT NOT NULL,
    frozen_json TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','published','failed','withdrawal_requested')),
    error_code TEXT,
    publication_json TEXT,
    withdrawal_id TEXT,
    PRIMARY KEY(operation_id,child_id)
);
CREATE INDEX IF NOT EXISTS product_plan_batch_attempts_withdrawal
ON product_plan_batch_attempts(withdrawal_id) WHERE withdrawal_id IS NOT NULL;
"""
    + f"""
CREATE TRIGGER IF NOT EXISTS product_plan_batch_withdrawal_failure
AFTER UPDATE OF status ON product_plan_withdrawals
WHEN OLD.status='queued' AND NEW.status='failed' AND (
    SELECT count(*) FROM product_plan_batch_attempts WHERE withdrawal_id=NEW.withdrawal_id
)=1
BEGIN
    {WITHDRAWAL_REVISION_UPDATE}
    {WITHDRAWAL_FAILURE_EVENT};
END;
CREATE TRIGGER IF NOT EXISTS product_plan_batch_withdrawal_success
AFTER UPDATE OF status ON product_plan_withdrawals
WHEN OLD.status='queued' AND NEW.status='succeeded' AND (
    SELECT count(*) FROM product_plan_batch_attempts WHERE withdrawal_id=NEW.withdrawal_id
)=1
BEGIN
    {WITHDRAWAL_REVISION_UPDATE}
END;
"""
)
