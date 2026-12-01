import assert from "node:assert/strict";
import { test } from "node:test";
import { GrantError, readGrantManagementContext } from "../index.ts";
import type { GrantManagementContext } from "../index.ts";
import { ids, metadata, response } from "./fixtures.ts";

const context: GrantManagementContext = {
  childId: ids.child,
  guardianId: ids.guardian,
  relationshipId: ids.other,
  relationshipRevision: 2,
  relationshipRole: "primary",
  relationshipVerified: true,
  timezone: "Asia/Shanghai",
  dataOrigin: "synthetic",
};

test("管理上下文单独读取主监护事实，保留真实只读元数据", async (t) => {
  t.mock.method(globalThis, "fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    assert.equal(input, `/api/v1/children/${ids.child}/grant-management-context`);
    assert.equal(init?.method, "GET");
    return response({ data: context, meta: metadata });
  });
  const actual = await readGrantManagementContext(ids.child, ids.guardian);
  assert.equal(actual.data.relationshipId, ids.other);
  assert.equal(actual.data.relationshipRole, "primary");
  assert.equal(actual.meta.serverTime, "2026-12-01T08:00:00.234567Z");
  assert.equal(actual.meta.operationId, null);
});

test("管理上下文必须绑定请求儿童及当前账号", async (t) => {
  let value = context;
  t.mock.method(globalThis, "fetch", async () => response({ data: value, meta: metadata }));
  for (const changed of [
    { ...context, childId: ids.other },
    { ...context, guardianId: ids.other },
  ]) {
    value = changed;
    await assert.rejects(
      readGrantManagementContext(ids.child, ids.guardian),
      (error: unknown) => error instanceof GrantError && error.kind === "contract",
    );
  }
});

test("关联角色和已验证事实不能由其他字段补造", async (t) => {
  let value: unknown;
  t.mock.method(globalThis, "fetch", async () => response({ data: value, meta: metadata }));
  for (const invalid of [
    { ...context, relationshipRole: "secondary" },
    { ...context, relationshipVerified: false },
    { ...context, relationshipId: null },
    { ...context, relationshipRevision: 0 },
    {
      childId: ids.child,
      guardianId: ids.guardian,
      createdBy: ids.guardian,
      guardianChildIds: [ids.child],
    },
  ]) {
    value = invalid;
    await assert.rejects(
      readGrantManagementContext(ids.child, ids.guardian),
      (error: unknown) => error instanceof GrantError && error.kind === "contract",
    );
  }
});

test("时区须能按IANA名称解析，资料来源只接受约定枚举", async (t) => {
  let value: unknown;
  t.mock.method(globalThis, "fetch", async () => response({ data: value, meta: metadata }));
  for (const invalid of [
    { ...context, timezone: "Not/AZone" },
    { ...context, timezone: "+08:00" },
    { ...context, timezone: " Asia/Shanghai" },
    { ...context, dataOrigin: "test" },
  ]) {
    value = invalid;
    await assert.rejects(
      readGrantManagementContext(ids.child, ids.guardian),
      (error: unknown) => error instanceof GrantError && error.kind === "contract",
    );
  }
});

test("管理上下文不接受写入或分页元数据", async (t) => {
  let meta: unknown;
  t.mock.method(globalThis, "fetch", async () => response({ data: context, meta }));
  for (const invalid of [
    { ...metadata, revision: 2 },
    { ...metadata, operationId: ids.operation },
    { ...metadata, nextCursor: "next", hasMore: true },
  ]) {
    meta = invalid;
    await assert.rejects(
      readGrantManagementContext(ids.child, ids.guardian),
      (error: unknown) => error instanceof GrantError && error.kind === "contract",
    );
  }
});

test("无效儿童或账号标识在请求前拒绝", async (t) => {
  const fetcher = t.mock.method(globalThis, "fetch", async () =>
    response({ data: context, meta: metadata }),
  );
  await assert.rejects(
    readGrantManagementContext("", ids.guardian),
    (error: unknown) => error instanceof GrantError && error.kind === "input",
  );
  await assert.rejects(
    readGrantManagementContext(ids.child, "invalid"),
    (error: unknown) => error instanceof GrantError && error.kind === "input",
  );
  assert.equal(fetcher.mock.callCount(), 0);
});
