import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, test } from "node:test";
import * as recovery from "../src/team/recovery.ts";
import {
  clearPending,
  loadPending,
  savePending,
  type PendingTeamOperation,
} from "../src/team/recovery.ts";

class TestStorage implements Storage {
  private readonly values = new Map<string, string>();
  readError: Error | null = null;
  writeError: Error | null = null;

  get length(): number {
    return this.values.size;
  }

  clear(): void {
    if (this.writeError) throw this.writeError;
    this.values.clear();
  }

  getItem(key: string): string | null {
    if (this.readError) throw this.readError;
    return this.values.get(key) ?? null;
  }

  key(index: number): string | null {
    return [...this.values.keys()][index] ?? null;
  }

  removeItem(key: string): void {
    if (this.writeError) throw this.writeError;
    this.values.delete(key);
  }

  setItem(key: string, value: string): void {
    if (this.writeError) throw this.writeError;
    this.values.set(key, value);
  }
}

const storageKey = "shenban.team.pending.v1";
const actorId = "11111111-1111-4111-8111-111111111111";
const otherActorId = "22222222-2222-4222-8222-222222222222";
const pendingA: PendingTeamOperation = {
  actorId,
  orgId: "33333333-3333-4333-8333-333333333333",
  operationId: "55555555-5555-4555-8555-555555555555",
  kind: "invite",
  targetId: null,
  expectedRevision: null,
};
const pendingB: PendingTeamOperation = {
  actorId,
  orgId: "44444444-4444-4444-8444-444444444444",
  operationId: "66666666-6666-4666-8666-666666666666",
  kind: "member",
  targetId: "77777777-7777-4777-8777-777777777777",
  expectedRevision: 2,
};

describe("成员恢复注册表", () => {
  let storage: TestStorage;
  let originalStorage: PropertyDescriptor | undefined;

  beforeEach(() => {
    originalStorage = Object.getOwnPropertyDescriptor(globalThis, "sessionStorage");
    storage = new TestStorage();
    Object.defineProperty(globalThis, "sessionStorage", { configurable: true, value: storage });
  });

  afterEach(() => {
    if (originalStorage) Object.defineProperty(globalThis, "sessionStorage", originalStorage);
    else Reflect.deleteProperty(globalThis, "sessionStorage");
  });

  test("同一账号的机构A与机构B分别保留各自待核对操作", () => {
    savePending(pendingA);
    savePending(pendingB);
    assert.deepEqual(loadPending(actorId, pendingA.orgId), pendingA);
    assert.deepEqual(loadPending(actorId, pendingB.orgId), pendingB);
  });

  test("结束机构A的操作后仍能恢复机构B且不清除其他模块", () => {
    storage.setItem("shenban.children.pending.v1", "保留其他模块记录");
    savePending(pendingA);
    savePending(pendingB);
    clearPending(pendingA);
    assert.equal(loadPending(actorId, pendingA.orgId), null);
    assert.deepEqual(loadPending(actorId, pendingB.orgId), pendingB);
    assert.equal(storage.getItem("shenban.children.pending.v1"), "保留其他模块记录");
  });

  test("旧操作完成回调不能清除同机构后来保存的新操作", () => {
    const next: PendingTeamOperation = {
      ...pendingA,
      operationId: "88888888-8888-4888-8888-888888888888",
    };
    savePending(pendingA);
    savePending(next);
    clearPending(pendingA);
    assert.deepEqual(loadPending(actorId, pendingA.orgId), next);
  });

  test("切换账号后不返回旧账号的标识且只删除本模块旧数据", () => {
    storage.setItem("shenban.children.pending.v1", "保留其他模块记录");
    savePending(pendingA);
    assert.equal(loadPending(otherActorId, pendingA.orgId), null);
    assert.equal(storage.getItem(storageKey), null);
    assert.equal(storage.getItem("shenban.children.pending.v1"), "保留其他模块记录");
  });

  test("旧账号的延迟结束回调不能清除新账号的记录", () => {
    const current: PendingTeamOperation = { ...pendingB, actorId: otherActorId };
    savePending(pendingA);
    savePending(current);
    clearPending(pendingA);
    assert.deepEqual(loadPending(otherActorId, current.orgId), current);
  });

  test("合法旧单对象可读取且下次保存迁移为规范列表", () => {
    storage.setItem(storageKey, JSON.stringify(pendingA));
    assert.deepEqual(loadPending(actorId, pendingA.orgId), pendingA);
    savePending(pendingB);
    const raw = storage.getItem(storageKey);
    assert.notEqual(raw, null);
    const saved: unknown = JSON.parse(raw ?? "null");
    assert.deepEqual(saved, [pendingA, pendingB]);
  });

  test("保存结构子类型时只持久化原六字段而不持久化敏感字段", () => {
    const supplied = {
      ...pendingA,
      body: { name: "敏感姓名" },
      token: "敏感令牌",
      proof: "敏感证明",
      contact: "敏感联系方式",
      name: "敏感姓名",
      identitySubject: "敏感身份主题",
      secret: "其他秘密",
    };
    savePending(supplied);
    const raw = storage.getItem(storageKey);
    assert.notEqual(raw, null);
    const saved: unknown = JSON.parse(raw ?? "null");
    assert.deepEqual(saved, [pendingA]);
    assert.deepEqual(loadPending(actorId, pendingA.orgId), pendingA);
  });

  test("存储中意外附带敏感字段的旧记录整项拒绝而不返回", () => {
    storage.setItem(storageKey, JSON.stringify({ ...pendingA, token: "意外秘密" }));
    assert.equal(loadPending(actorId, pendingA.orgId), null);
    assert.equal(storage.getItem(storageKey), null);
  });

  test("同一机构有重复记录时不猜测哪个操作才是真的", () => {
    storage.setItem(
      storageKey,
      JSON.stringify([
        pendingA,
        { ...pendingA, operationId: "88888888-8888-4888-8888-888888888888" },
        pendingB,
      ]),
    );
    assert.equal(loadPending(actorId, pendingA.orgId), null);
    assert.equal(storage.getItem(storageKey), null);
  });

  test("无效字段或混杂账号的注册表不会作为可恢复记录返回", () => {
    const invalid: readonly unknown[] = [
      null,
      "不是操作记录",
      {},
      { ...pendingA, kind: ["invite"] },
      { ...pendingA, kind: "unknown" },
      { ...pendingA, actorId: "invalid" },
      { ...pendingA, orgId: "invalid" },
      { ...pendingA, operationId: "invalid" },
      { ...pendingA, targetId: "invalid" },
      { ...pendingA, expectedRevision: 0 },
      { ...pendingA, expectedRevision: 1.5 },
      { ...pendingA, expectedRevision: Number.MAX_SAFE_INTEGER + 1 },
      [pendingA, { ...pendingB, actorId: otherActorId }],
      [pendingA, { ...pendingB, proof: "意外秘密" }],
      [pendingA, pendingA],
    ];
    for (const value of invalid) {
      storage.setItem(storageKey, JSON.stringify(value));
      assert.equal(loadPending(actorId, pendingA.orgId), null);
      assert.equal(storage.getItem(storageKey), null);
    }
  });

  test("只统计同账号其他机构的操作且未选择机构时统计全部", () => {
    savePending(pendingA);
    savePending(pendingB);
    assert.equal(recovery.pendingInOtherOrganizations(actorId, pendingA.orgId), 1);
    assert.equal(recovery.pendingInOtherOrganizations(actorId, pendingB.orgId), 1);
    assert.equal(recovery.pendingInOtherOrganizations(actorId, null), 2);
    assert.equal(loadPending(actorId, null), null);
    clearPending(pendingA);
    assert.equal(recovery.pendingInOtherOrganizations(actorId, pendingB.orgId), 0);
    assert.equal(recovery.pendingInOtherOrganizations(actorId, null), 1);
    assert.equal(recovery.pendingInOtherOrganizations(otherActorId, null), 0);
    assert.equal(storage.getItem(storageKey), null);
  });

  test("损坏或空白的存储文本不会留下可误读的恢复数据", () => {
    for (const raw of ["{", "", " ", "undefined"]) {
      storage.setItem(storageKey, raw);
      assert.equal(loadPending(actorId, pendingA.orgId), null);
      assert.equal(storage.getItem(storageKey), null);
      savePending(pendingB);
      assert.deepEqual(loadPending(actorId, pendingB.orgId), pendingB);
    }
  });

  test("保存被配额拒绝时原样抛出异常且保留原机构记录", () => {
    savePending(pendingA);
    const failure = new DOMException("测试存储配额拒绝", "QuotaExceededError");
    storage.writeError = failure;
    assert.throws(
      () => savePending(pendingB),
      (error: unknown) => error === failure,
    );
    storage.writeError = null;
    assert.deepEqual(loadPending(actorId, pendingA.orgId), pendingA);
    assert.equal(loadPending(actorId, pendingB.orgId), null);
  });

  test("清除被拒绝时原样抛出异常且不声称记录已清除", () => {
    savePending(pendingA);
    const failure = new DOMException("测试存储清除拒绝", "SecurityError");
    storage.writeError = failure;
    assert.throws(
      () => clearPending(pendingA),
      (error: unknown) => error === failure,
    );
    storage.writeError = null;
    assert.deepEqual(loadPending(actorId, pendingA.orgId), pendingA);
  });

  test("读取被拒绝时只读接口返回空而保存不能绕过读取失败", () => {
    savePending(pendingA);
    const failure = new DOMException("测试存储读取拒绝", "SecurityError");
    storage.readError = failure;
    assert.equal(loadPending(actorId, pendingA.orgId), null);
    assert.equal(recovery.pendingInOtherOrganizations(actorId, null), 0);
    assert.throws(
      () => savePending(pendingB),
      (error: unknown) => error === failure,
    );
    storage.readError = null;
    assert.deepEqual(loadPending(actorId, pendingA.orgId), pendingA);
  });

  test("浏览器连存储对象访问都拒绝时读取为空且保存异常可见", () => {
    const failure = new DOMException("测试浏览器存储权限拒绝", "SecurityError");
    Object.defineProperty(globalThis, "sessionStorage", {
      configurable: true,
      get(): Storage {
        throw failure;
      },
    });
    assert.equal(loadPending(actorId, pendingA.orgId), null);
    assert.equal(recovery.pendingInOtherOrganizations(actorId, null), 0);
    assert.throws(
      () => savePending(pendingA),
      (error: unknown) => error === failure,
    );
  });

  test("非法待保存标识和版本在改变已有注册表前被拒绝", () => {
    savePending(pendingA);
    for (const invalid of [
      { ...pendingB, actorId: "invalid" },
      { ...pendingB, orgId: "invalid" },
      { ...pendingB, operationId: "invalid" },
      { ...pendingB, targetId: "invalid" },
      { ...pendingB, expectedRevision: 0 },
    ]) {
      assert.throws(() => savePending(invalid), TypeError);
      assert.deepEqual(loadPending(actorId, pendingA.orgId), pendingA);
      assert.equal(loadPending(actorId, pendingB.orgId), null);
    }
  });
});
