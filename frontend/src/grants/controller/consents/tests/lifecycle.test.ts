import assert from "node:assert/strict";
import { test } from "node:test";
import { ConsentFlow } from "../flow.ts";
import { ConsentPendingStore } from "../pending.ts";
import { Host, MemoryStorage, consent, context, deferredResponse, ids, reply } from "./fixtures.ts";

function started() {
  let resolve: () => void = () => {};
  const promise = new Promise<void>((accept) => {
    resolve = accept;
  });
  return { promise, resolve };
}

test("旧文档请求迟到不能覆盖新用途，关闭清空确认码", async (t) => {
  const host = new Host();
  const flow = new ConsentFlow(host, () => {}, new ConsentPendingStore(() => new MemoryStorage()));
  const old = deferredResponse();
  const began = started();
  t.mock.method(globalThis, "fetch", async (input: RequestInfo | URL) => {
    if (String(input).includes("purpose=service")) {
      began.resolve();
      return old.promise;
    }
    return reply(context("model_improvement"), 0);
  });
  const previous = flow.openCreate("service");
  await began.promise;
  await flow.openCreate("model_improvement");
  old.resolve(reply(context("service"), 0));
  await previous;
  assert.equal(flow.state?.purpose, "model_improvement");
  assert.equal(flow.state?.phase, "ready");
  flow.edit("code", "private-code");
  flow.close();
  assert.equal(flow.state, null);
  assert.equal(flow.dirty, false);
});

test("真实发送边界之前关闭，重验迟到也不能发出POST", async (t) => {
  const host = new Host();
  const storage = new MemoryStorage();
  const flow = new ConsentFlow(host, () => {}, new ConsentPendingStore(() => storage));
  let posts = 0;
  t.mock.method(globalThis, "fetch", async (_input: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === "POST") posts++;
    return reply(context("service"), 0);
  });
  await flow.openCreate("service");
  flow.edit("code", "private-code");
  flow.edit("confirmed", true);
  const gate = started();
  host.check = async () => {
    await gate.promise;
    return true;
  };
  const sending = flow.submit();
  flow.close();
  gate.resolve();
  await sending;
  assert.equal(posts, 0);
  assert.equal(storage.length, 0);
});

test("发送中原对话框关闭，迟到成功不能重开页面或丢掉原提交标识", async (t) => {
  const host = new Host();
  const storage = new MemoryStorage();
  let visible = true;
  const flow = new ConsentFlow(
    host,
    () => {},
    new ConsentPendingStore(() => storage),
    () => visible,
  );
  const delayed = deferredResponse();
  const began = started();
  let key: string | null = null;
  t.mock.method(globalThis, "fetch", async (_input: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === "POST") {
      key = new Headers(init.headers).get("Idempotency-Key");
      began.resolve();
      return delayed.promise;
    }
    return reply(context("service"), 0);
  });
  await flow.openCreate("service");
  flow.edit("code", "trusted-confirmation-ref");
  flow.edit("confirmed", true);
  const sending = flow.submit();
  await began.promise;
  visible = false;
  delayed.resolve(reply(consent(), 1, key, 201));
  await sending;
  assert.equal(flow.state, null);
  assert.equal(flow.pending?.operationId, key);
  assert.equal(host.refreshes, 0);
  assert.equal(flow.dirty, false);
});

test("提交前的父页面重绘若已切换孩子，不能再把旧正文发给旧上下文", async (t) => {
  const host = new Host();
  const storage = new MemoryStorage();
  const flow = new ConsentFlow(
    host,
    () => {
      if (flow.state?.phase === "submitting") host.point = { ...host.point, childId: ids.other };
    },
    new ConsentPendingStore(() => storage),
  );
  let posts = 0;
  t.mock.method(globalThis, "fetch", async (_input: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === "POST") posts++;
    return reply(context("service"), 0);
  });
  await flow.openCreate("service");
  flow.edit("code", "trusted-confirmation-ref");
  flow.edit("confirmed", true);
  await flow.submit();
  assert.equal(posts, 0);
  assert.equal(flow.state, null);
  assert.equal(flow.dirty, false);
});
