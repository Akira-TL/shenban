import assert from "node:assert/strict";
import { test } from "node:test";
import type { ConsentPending } from "../contracts.ts";
import { ConsentPendingStore } from "../pending.ts";
import { MemoryStorage, ids, scope } from "./fixtures.ts";

const pending: ConsentPending = {
  actorId: ids.actor,
  childId: ids.child,
  purpose: "service",
  operationId: ids.other,
  consentId: null,
  expectedRevision: 0,
  action: "create",
};

test("只允许最小恢复标识，含确认码等正文的对象不能进入存储", () => {
  const storage = new MemoryStorage();
  const store = new ConsentPendingStore(() => storage);
  const secret = { ...pending, evidenceRef: "private-confirmation", reason: "private-reason" };
  assert.throws(() => store.save(secret));
  assert.equal(storage.length, 0);
  store.save(pending);
  assert.deepEqual(store.list(scope), [pending]);
});

test("不同孩子和账号的恢复标识分开，清理不影响其他用途", () => {
  const storage = new MemoryStorage();
  const store = new ConsentPendingStore(() => storage);
  store.save(pending);
  store.save({ ...pending, purpose: "voice_synthesis", operationId: ids.job });
  store.save({ ...pending, actorId: ids.other, childId: ids.other });
  assert.equal(store.list(scope).length, 2);
  store.remove(pending);
  assert.equal(store.list(scope)[0]?.purpose, "voice_synthesis");
  assert.equal(store.list({ ...scope, userId: ids.other, childId: ids.other }).length, 1);
});

test("损坏的存储不静默清空，不覆盖尚未核对的原提交", () => {
  const storage = new MemoryStorage();
  const store = new ConsentPendingStore(() => storage);
  storage.setItem("shenban.family-consent.pending.v1", "corrupted");
  assert.throws(() => store.list(scope));
  assert.throws(() => store.save(pending));
  assert.equal(storage.getItem("shenban.family-consent.pending.v1"), "corrupted");
});
