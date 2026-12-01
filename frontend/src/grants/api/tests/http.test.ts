import assert from "node:assert/strict";
import { test } from "node:test";
import {
  GrantError,
  readGrant,
  readGrantContext,
  readGrantOperation,
  saveGrant,
} from "../index.ts";
import {
  configured,
  contextReply,
  deferredResponse,
  ids,
  metadata,
  operationReply,
  readReply,
  response,
  saveOptions,
  target,
  writeReply,
} from "./fixtures.ts";

const invalidMetadata: readonly { readonly name: string; readonly meta: unknown }[] = [
  { name: "缺少元数据字段", meta: { requestId: ids.request, serverTime: metadata.serverTime } },
  { name: "额外元数据字段", meta: { ...metadata, revision: 1, sensitive: "不应返回" } },
  { name: "伪布尔值", meta: { ...metadata, revision: 1, hasMore: "false" } },
  { name: "读取携带操作标识", meta: { ...metadata, revision: 1, operationId: ids.operation } },
  { name: "伪造当前版本", meta: { ...metadata, revision: 2 } },
  { name: "非法请求标识", meta: { ...metadata, revision: 1, requestId: "not-a-uuid" } },
  {
    name: "读取时间早于更新一微秒",
    meta: { ...metadata, revision: 1, serverTime: "2026-12-01T07:00:00.123455Z" },
  },
];

for (const invalid of invalidMetadata) {
  test(`读取拒绝无效元数据：${invalid.name}`, async (t) => {
    t.mock.method(globalThis, "fetch", async () =>
      response({ data: configured, meta: invalid.meta }),
    );
    await assert.rejects(
      readGrant(target),
      (error: unknown) => error instanceof GrantError && error.kind === "contract",
    );
  });
}

const invalidWrites: readonly { readonly name: string; readonly reply: unknown }[] = [
  {
    name: "错误操作键",
    reply: { ...writeReply(), meta: { ...writeReply().meta, operationId: ids.other } },
  },
  { name: "省略操作键", reply: { ...writeReply(), meta: { ...metadata, revision: 1 } } },
  {
    name: "非相邻版本",
    reply: {
      ...writeReply(),
      data: { ...configured, revision: 2, grantVersion: 2 },
      meta: { ...writeReply().meta, revision: 2 },
    },
  },
  {
    name: "机构不一致",
    reply: writeReply({
      ...configured,
      orgId: ids.other,
      subject: { ...configured.subject, orgId: ids.other },
    }),
  },
  { name: "保存范围不一致", reply: writeReply({ ...configured, scopes: ["audio.read"] }) },
  {
    name: "操作时间不可信",
    reply: {
      ...writeReply(),
      meta: { ...writeReply().meta, serverTime: "2026-12-01T07:00:00.123455Z" },
    },
  },
];

for (const invalid of invalidWrites) {
  test(`写响应不可信时保留结果未确认：${invalid.name}`, async (t) => {
    t.mock.method(globalThis, "fetch", async () => response(invalid.reply));
    await assert.rejects(
      saveGrant(saveOptions),
      (error: unknown) =>
        error instanceof GrantError && error.kind === "contract" && error.outcomeUnknown,
    );
  });
}

test("提交前取消不发送请求，结果不标记为未知", async (t) => {
  const controller = new AbortController();
  controller.abort();
  const fetcher = t.mock.method(globalThis, "fetch", async () => response(writeReply()));
  await assert.rejects(
    saveGrant({ ...saveOptions, signal: controller.signal }),
    (error: unknown) =>
      error instanceof GrantError && error.interruption === "aborted" && !error.outcomeUnknown,
  );
  assert.equal(fetcher.mock.callCount(), 0);
});

test("在途写入取消不能解释成回滚，迟到成功仍需查原操作", async (t) => {
  const controller = new AbortController();
  const delayed = deferredResponse();
  t.mock.method(globalThis, "fetch", async () => delayed.promise);
  const request = saveGrant({ ...saveOptions, signal: controller.signal });
  controller.abort();
  delayed.resolve(response(writeReply()));
  await assert.rejects(
    request,
    (error: unknown) =>
      error instanceof GrantError &&
      error.kind === "network" &&
      error.interruption === "aborted" &&
      error.outcomeUnknown,
  );
});

test("读取取消拒绝迟到响应且不产生写入未知状态", async (t) => {
  const controller = new AbortController();
  const delayed = deferredResponse();
  t.mock.method(globalThis, "fetch", async () => delayed.promise);
  const request = readGrant({ ...target, signal: controller.signal });
  controller.abort();
  delayed.resolve(response(readReply()));
  await assert.rejects(
    request,
    (error: unknown) =>
      error instanceof GrantError && error.interruption === "aborted" && !error.outcomeUnknown,
  );
});

test("网络失败不自动重发写入或生成新键", async (t) => {
  const fetcher = t.mock.method(globalThis, "fetch", async () => {
    throw new TypeError("offline");
  });
  await assert.rejects(
    saveGrant(saveOptions),
    (error: unknown) =>
      error instanceof GrantError && error.kind === "network" && error.outcomeUnknown,
  );
  assert.equal(fetcher.mock.callCount(), 1);
});

test("409保留服务端当前版本0及字段错误，不标记为不确定提交", async (t) => {
  t.mock.method(globalThis, "fetch", async () =>
    response(
      {
        error: {
          code: "REVISION_CONFLICT",
          message: "授权版本冲突",
          requestId: ids.request,
          fieldErrors: [{ field: "expectedRevision", code: "INVALID_FIELD", message: "版本错误" }],
          retryable: false,
          currentRevision: 0,
        },
      },
      { status: 409 },
    ),
  );
  await assert.rejects(
    saveGrant(saveOptions),
    (error: unknown) =>
      error instanceof GrantError &&
      error.kind === "response" &&
      error.currentRevision === 0 &&
      !error.outcomeUnknown &&
      error.fieldErrors[0]?.field === "expectedRevision",
  );
});

for (const status of [401, 403, 404, 422, 503]) {
  test(`服务端拒绝${status}按响应分类并保留未知结果语义`, async (t) => {
    const fetcher = t.mock.method(globalThis, "fetch", async () =>
      response(
        {
          error: {
            code: status === 503 ? "SERVICE_UNAVAILABLE" : "GRANT_DENIED",
            message: "受控拒绝",
            requestId: ids.request,
            fieldErrors: [],
            retryable: status === 503,
            currentRevision: null,
          },
        },
        { status },
      ),
    );
    await assert.rejects(
      saveGrant(saveOptions),
      (error: unknown) =>
        error instanceof GrantError &&
        error.kind === "response" &&
        error.status === status &&
        error.outcomeUnknown === (status === 503),
    );
    assert.equal(fetcher.mock.callCount(), 1);
  });
}

test("看似拒绝但错误正文无法核验时不武断确认写入未发生", async (t) => {
  t.mock.method(globalThis, "fetch", async () => new Response("gateway failure", { status: 403 }));
  await assert.rejects(
    saveGrant(saveOptions),
    (error: unknown) => error instanceof GrantError && error.outcomeUnknown,
  );
});

test("请求标头与回执请求标识不一致时拒绝成功", async (t) => {
  t.mock.method(globalThis, "fetch", async () =>
    response(writeReply(), { headers: { "X-Request-ID": ids.other } }),
  );
  await assert.rejects(
    saveGrant(saveOptions),
    (error: unknown) =>
      error instanceof GrantError && error.kind === "contract" && error.outcomeUnknown,
  );
});

test("历史操作不能更换儿童、机构或返回的原操作标识", async (t) => {
  t.mock.method(globalThis, "fetch", async () => response(operationReply()));
  for (const options of [
    { ...target, childId: ids.other, operationId: ids.operation },
    { ...target, orgId: ids.other, operationId: ids.operation },
    { ...target, operationId: ids.other },
  ])
    await assert.rejects(
      readGrantOperation(options),
      (error: unknown) => error instanceof GrantError && error.kind === "contract",
    );
});

test("政策已到期或内部对象机构不同，不能成为可用上下文", async (t) => {
  t.mock.method(globalThis, "fetch", async () =>
    response({
      ...contextReply,
      data: {
        ...contextReply.data,
        policy: { ...contextReply.data.policy, validUntil: metadata.serverTime },
      },
    }),
  );
  await assert.rejects(
    readGrantContext(target),
    (error: unknown) => error instanceof GrantError && error.kind === "contract",
  );
});

test("输入错误在网络之前拒绝，不能冒充未知提交", async (t) => {
  const fetcher = t.mock.method(globalThis, "fetch", async () => response(writeReply()));
  for (const options of [
    { ...saveOptions, idempotencyKey: "not-a-uuid" },
    { ...saveOptions, csrfToken: "" },
    { ...saveOptions, body: { ...saveOptions.body, scopes: [] } },
    { ...saveOptions, body: { ...saveOptions.body, purposes: [] } },
    { ...saveOptions, body: { ...saveOptions.body, expectedRevision: -1 } },
    { ...saveOptions, body: { ...saveOptions.body, orgId: ids.other } },
  ])
    await assert.rejects(
      saveGrant(options),
      (error: unknown) =>
        error instanceof GrantError && error.kind === "input" && !error.outcomeUnknown,
    );
  assert.equal(fetcher.mock.callCount(), 0);
});
