import assert from "node:assert/strict";
import { test } from "node:test";
import { GrantLedger } from "./pending.ts";
import type { PendingGrant } from "./pending.ts";

class MemoryStorage {
  value: string | null = null;
  full = false;
  getItem(_key: string): string | null {
    return this.value;
  }
  setItem(_key: string, value: string): void {
    if (this.full) throw new Error("容量不足");
    this.value = value;
  }
}

const first: PendingGrant = {
  userId: "11111111-1111-4111-8111-111111111111",
  childId: "22222222-2222-4222-8222-222222222222",
  subjectType: "organization",
  subjectId: "33333333-3333-4333-8333-333333333333",
  orgId: "33333333-3333-4333-8333-333333333333",
  operationId: "44444444-4444-4444-8444-444444444444",
  expectedRevision: 0,
  action: "configured",
};

test("相同标识不能记录不同对象，旧完成回调不能清除新请求", () => {
  const store = new GrantLedger(new MemoryStorage());
  store.remember(first);
  assert.throws(() =>
    store.remember({ ...first, subjectId: "55555555-5555-4555-8555-555555555555" }),
  );
  store.finish(first);
  const next = { ...first, operationId: "66666666-6666-4666-8666-666666666666" };
  store.remember(next);
  store.finish(first);
  assert.deepEqual(store.read(first.userId), [next]);
  assert.deepEqual(store.read("77777777-7777-4777-8777-777777777777"), []);
});

test("存储失败不能丢弃原操作，损坏内容不回显", () => {
  const storage = new MemoryStorage();
  const store = new GrantLedger(storage);
  store.remember(first);
  storage.full = true;
  assert.throws(() => store.finish(first));
  assert.deepEqual(store.read(first.userId), [first]);
  storage.value = "不应回显的秘密内容";
  assert.throws(
    () => store.read(first.userId),
    (error: unknown) => error instanceof Error && !error.message.includes("不应回显的秘密内容"),
  );
});
