SCHEMA = """
CREATE TABLE IF NOT EXISTS product_reward_policies (
    version TEXT PRIMARY KEY,
    policy_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS product_reward_badge_rules (
    badge_id TEXT NOT NULL,
    rule_version_id TEXT NOT NULL,
    definition_json TEXT NOT NULL,
    PRIMARY KEY(badge_id,rule_version_id)
);
CREATE TABLE IF NOT EXISTS product_reward_accounts (
    child_id TEXT PRIMARY KEY REFERENCES product_children(child_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS product_reward_ledger (
    entry_id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL REFERENCES product_reward_accounts(child_id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK(revision>0),
    source_event_id TEXT NOT NULL,
    rule_version_id TEXT NOT NULL REFERENCES product_reward_policies(version),
    kind TEXT NOT NULL CHECK(kind IN ('training','exchange')),
    delta INTEGER NOT NULL,
    balance_after INTEGER NOT NULL CHECK(balance_after>=0),
    growth_delta INTEGER NOT NULL CHECK(growth_delta>=0),
    growth_after INTEGER NOT NULL CHECK(growth_after>=0),
    activity_date TEXT,
    created_at REAL NOT NULL,
    UNIQUE(child_id,revision),
    UNIQUE(child_id,source_event_id,rule_version_id),
    CHECK((kind='training' AND delta>=0 AND activity_date IS NOT NULL)
       OR (kind='exchange' AND delta<0 AND growth_delta=0 AND activity_date IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS product_reward_training_once
    ON product_reward_ledger(child_id,source_event_id) WHERE kind='training';
CREATE INDEX IF NOT EXISTS product_reward_training_daily
    ON product_reward_ledger(child_id,activity_date) WHERE kind='training';
CREATE TRIGGER IF NOT EXISTS product_reward_ledger_immutable
    BEFORE UPDATE ON product_reward_ledger
    BEGIN SELECT RAISE(ABORT, 'reward ledger entries are immutable'); END;
CREATE TABLE IF NOT EXISTS product_reward_processed_training (
    child_id TEXT NOT NULL REFERENCES product_reward_accounts(child_id) ON DELETE CASCADE,
    source_event_id TEXT NOT NULL,
    rule_version_id TEXT NOT NULL REFERENCES product_reward_policies(version),
    outcome TEXT NOT NULL CHECK(outcome IN ('awarded','ineligible','daily_limit')),
    PRIMARY KEY(child_id,source_event_id)
);
CREATE TABLE IF NOT EXISTS product_reward_training_sources (
    completion_event_id TEXT PRIMARY KEY
        REFERENCES product_training_completions(completion_event_id) ON DELETE CASCADE,
    child_id TEXT NOT NULL REFERENCES product_reward_accounts(child_id) ON DELETE CASCADE,
    rule_version_id TEXT NOT NULL REFERENCES product_reward_policies(version),
    confirmed_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS product_reward_training_sources_child
    ON product_reward_training_sources(child_id,rule_version_id);
CREATE TABLE IF NOT EXISTS product_reward_entitlements (
    child_id TEXT NOT NULL REFERENCES product_reward_accounts(child_id) ON DELETE CASCADE,
    item_id TEXT NOT NULL,
    exchange_id TEXT NOT NULL UNIQUE,
    acquired_at REAL NOT NULL,
    PRIMARY KEY(child_id,item_id)
);
CREATE TABLE IF NOT EXISTS product_reward_outfits (
    child_id TEXT PRIMARY KEY REFERENCES product_reward_accounts(child_id) ON DELETE CASCADE,
    slots_json TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>0)
);
CREATE TABLE IF NOT EXISTS product_reward_operations (
    child_id TEXT NOT NULL REFERENCES product_reward_accounts(child_id) ON DELETE CASCADE,
    actor_id TEXT NOT NULL,
    action TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    result_json TEXT NOT NULL,
    PRIMARY KEY(actor_id,action,operation_id)
);
CREATE INDEX IF NOT EXISTS product_reward_operations_child ON product_reward_operations(child_id);
CREATE TABLE IF NOT EXISTS product_reward_celebrations (
    celebration_id TEXT PRIMARY KEY,
    child_id TEXT NOT NULL REFERENCES product_reward_accounts(child_id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK(kind IN ('badge','level')),
    resource_id TEXT NOT NULL,
    rule_version_id TEXT NOT NULL,
    unlocked_at REAL NOT NULL,
    seen_at REAL,
    UNIQUE(child_id,kind,resource_id,rule_version_id)
);
CREATE TABLE IF NOT EXISTS product_reward_level_items (
    child_id TEXT NOT NULL REFERENCES product_reward_accounts(child_id) ON DELETE CASCADE,
    item_id TEXT NOT NULL,
    level INTEGER NOT NULL CHECK(level>0),
    celebration_id TEXT NOT NULL REFERENCES product_reward_celebrations(celebration_id) ON DELETE CASCADE,
    PRIMARY KEY(child_id,item_id)
);
CREATE INDEX IF NOT EXISTS product_reward_level_items_celebration
    ON product_reward_level_items(child_id,celebration_id);
CREATE TABLE IF NOT EXISTS product_reward_badges (
    child_id TEXT NOT NULL REFERENCES product_reward_accounts(child_id) ON DELETE CASCADE,
    badge_id TEXT NOT NULL,
    rule_version_id TEXT NOT NULL,
    definition_json TEXT NOT NULL,
    celebration_id TEXT NOT NULL REFERENCES product_reward_celebrations(celebration_id) ON DELETE CASCADE,
    PRIMARY KEY(child_id,badge_id,rule_version_id)
);
CREATE TRIGGER IF NOT EXISTS product_reward_erasure
    AFTER UPDATE OF disposed_at ON product_data_deletion_children
    WHEN NEW.disposed_at IS NOT NULL
    BEGIN DELETE FROM product_reward_accounts WHERE child_id=NEW.child_id; END;
"""
