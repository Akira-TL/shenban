import assert from "node:assert/strict";
import { test } from "node:test";
import { GrantError, readGrantOperation, saveGrant } from "../index.ts";
import type { GrantConfiguration, GrantView } from "../index.ts";
import {
  active,
  configuration,
  configured,
  ids,
  operationReply,
  pending,
  response,
  saveOptions,
  target,
  writeReply,
} from "./fixtures.ts";

test("确认回执仍只有旧授权上限时，不能宣称新增配置已生效", async (t) => {
  t.mock.method(globalThis, "fetch", async () => response(writeReply(pending)));
  await assert.rejects(
    saveGrant({
      ...saveOptions,
      body: {
        ...saveOptions.body,
        scopes: pending.scopes,
        purposes: pending.purposes,
        expiresAt: pending.expiresAt,
        status: "active",
        expectedRevision: 2,
      },
    }),
    (error: unknown) =>
      error instanceof GrantError && error.kind === "contract" && error.outcomeUnknown,
  );
});

test("撤回回执保留原配置，不能要求服务端采用撤回请求里的新配置", async (t) => {
  const revoked: GrantView = {
    ...configured,
    status: "revoked",
    effectiveStatus: "revoked",
    needsConfirmation: false,
    revision: 2,
    grantVersion: 2,
  };
  t.mock.method(globalThis, "fetch", async () => response(writeReply(revoked)));
  const actual = await saveGrant({
    ...saveOptions,
    body: {
      ...saveOptions.body,
      status: "revoked",
      expectedRevision: 1,
      scopes: ["audio.read"],
      expiresAt: "2020-01-01T00:00:00Z",
    },
  });
  assert.equal(actual.data.status, "revoked");
  assert.deepEqual(actual.data.scopes, ["report.read", "plan.read"]);
  assert.equal(actual.data.authorization, null);
});

test("历史生效回执期限已过仍是可读取的历史，不据当前时间篡改状态", async (t) => {
  const historical: GrantConfiguration = { ...configuration, expiresAt: "2021-01-01T00:00:00Z" };
  const value: GrantView = {
    ...active,
    ...historical,
    authorization: historical,
    createdAt: "2020-01-01T00:00:00Z",
    updatedAt: "2020-01-02T00:00:00Z",
  };
  const fetcher = t.mock.method(globalThis, "fetch", async () => response(operationReply(value)));
  const actual = await readGrantOperation({
    ...target,
    operationId: ids.operation,
    expectedRevision: 1,
  });
  assert.equal(actual.data.result.status, "active");
  assert.equal(actual.data.result.authorization?.expiresAt, "2021-01-01T00:00:00Z");
  assert.equal(fetcher.mock.callCount(), 1);
});

test("计划修改可先保存，明确确认前不能提交启用", async (t) => {
  const value: GrantView = { ...configured, scopes: ["plan.write"] };
  const fetcher = t.mock.method(globalThis, "fetch", async () => response(writeReply(value)));
  await assert.rejects(
    saveGrant({
      ...saveOptions,
      body: {
        ...saveOptions.body,
        scopes: ["plan.write"],
        status: "active",
        expectedRevision: 1,
      },
    }),
    (error: unknown) =>
      error instanceof GrantError && error.kind === "input" && !error.outcomeUnknown,
  );
  const saved = await saveGrant({
    ...saveOptions,
    body: { ...saveOptions.body, scopes: ["plan.write"] },
  });
  assert.equal(saved.data.needsConfirmation, true);
  assert.equal(fetcher.mock.callCount(), 1);
});
