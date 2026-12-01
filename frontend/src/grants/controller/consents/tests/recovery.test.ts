import assert from "node:assert/strict";
import { test } from "node:test";
import { ConsentFlow } from "../flow.ts";
import { ConsentPendingStore } from "../pending.ts";
import {
  Host,
  MemoryStorage,
  consent,
  context,
  denied,
  ids,
  meta,
  reply,
  revoked,
} from "./fixtures.ts";

function setup() {
  const host = new Host();
  const storage = new MemoryStorage();
  const store = new ConsentPendingStore(() => storage);
  const flow = new ConsentFlow(host, () => {}, store);
  return { host, storage, store, flow };
}

function confirm(flow: ConsentFlow): void {
  flow.edit("code", "trusted-confirmation-ref");
  flow.edit("confirmed", true);
}

test("创建中断只保留最小标识；重开后查历史再读当前，不能重发POST", async (t) => {
  const { flow, host, storage } = setup();
  let failed = true;
  let posts = 0;
  let operationId = "";
  const reads: string[] = [];
  t.mock.method(globalThis, "fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input);
    if (init?.method === "POST") {
      posts++;
      throw new TypeError("controlled network failure");
    }
    reads.push(path);
    if (path.includes("/consent-operations/"))
      return reply({ operationId, childId: ids.child, status: "completed", result: consent() });
    if (path.includes("includeHistory=false")) return reply(failed ? [] : [revoked()]);
    return reply(context("service", failed ? null : revoked()), failed ? 0 : 1);
  });
  await flow.openCreate("service");
  confirm(flow);
  await flow.submit();
  const original = flow.pending;
  assert.ok(original);
  operationId = original.operationId;
  assert.equal(flow.state?.phase, "unknown");
  assert.equal(flow.state?.code, "");
  const saved = storage.getItem("shenban.family-consent.pending.v1") ?? "";
  assert.doesNotMatch(saved, /trusted-confirmation-ref|csrf|documents|reason/);
  flow.close();
  failed = false;
  host.nextConsents = [revoked()];
  await flow.openCreate("service");
  await flow.submit();
  assert.equal(posts, 1);
  await flow.queryPending();
  assert.equal(flow.pending, null);
  assert.equal(flow.state, null);
  assert.equal(posts, 1);
  assert.equal(host.refreshes, 1);
  assert.match(host.state.notice?.message ?? "", /历史同意当前未生效/);
  const index = reads.findIndex((path) => path.includes("/consent-operations/"));
  assert.ok(
    index >= 0 && reads.slice(index + 1).some((path) => path.includes("includeHistory=false")),
  );
});

test("原操作404不能认定取消，保留原UUID且不生成新写入", async (t) => {
  const { flow } = setup();
  let posts = 0;
  t.mock.method(globalThis, "fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === "POST") {
      posts++;
      throw new TypeError("controlled network failure");
    }
    if (String(input).includes("includeHistory=false")) return reply([]);
    return String(input).includes("/consent-operations/")
      ? denied(404)
      : reply(context("service"), 0);
  });
  await flow.openCreate("service");
  confirm(flow);
  await flow.submit();
  const key = flow.pending?.operationId;
  await flow.queryPending();
  assert.equal(flow.pending?.operationId, key);
  assert.equal(posts, 1);
  assert.equal(flow.state?.phase, "unknown");
  assert.match(flow.state?.notice?.message ?? "", /不能据此认定提交已取消/);
});

test("撤回中断后读取同一ID的当前事实，不编造私有回执或任务完成", async (t) => {
  const { flow, host } = setup();
  const initial = consent();
  const after = revoked();
  host.currentConsents = [initial];
  host.nextConsents = [after];
  let sent = false;
  let posts = 0;
  t.mock.method(globalThis, "fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input);
    if (init?.method === "POST") {
      sent = true;
      posts++;
      throw new TypeError("controlled network failure");
    }
    if (path.includes("/policy"))
      return reply({
        ...context("service"),
        consentId: initial.consentId,
        childId: ids.child,
        currentConsent: undefined,
        currentRevision: undefined,
      });
    if (path.includes("includeHistory=true")) return reply([after]);
    if (path.includes("includeHistory=false")) return reply([sent ? after : initial]);
    return reply(context("service", sent ? after : initial), 1);
  });
  await flow.openRevoke(initial);
  flow.edit("reason", "私密原因仅在内存");
  flow.edit("confirmed", true);
  await flow.submit();
  assert.equal(flow.state?.reason, "");
  assert.equal(flow.pending?.consentId, initial.consentId);
  await flow.queryPending();
  assert.equal(posts, 1);
  assert.equal(flow.pending, null);
  assert.ok(host.scope());
  assert.match(host.state.notice?.message ?? "", /只确认当前事实/);
  assert.match(host.state.notice?.message ?? "", /不证明原操作或后续处置任务已经完成/);
});

test("一个用途结果未知时不阻断同一孩子的其他用途", async (t) => {
  const { flow, host } = setup();
  let posts = 0;
  t.mock.method(globalThis, "fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === "POST") {
      posts++;
      throw new TypeError("controlled network failure");
    }
    return reply(
      context(String(input).includes("purpose=voice_synthesis") ? "voice_synthesis" : "service"),
      0,
    );
  });
  await flow.openCreate("service");
  confirm(flow);
  await flow.submit();
  await flow.openCreate("voice_synthesis");
  assert.equal(flow.state?.purpose, "voice_synthesis");
  assert.equal(flow.state?.phase, "ready");
  assert.equal(flow.pending, null);
  assert.equal(flow.pendingItems.length, 1);
  assert.equal(host.rejected, 0);
  assert.equal(posts, 1);
});

test("关闭和换账号后，旧账户待核对标识不会暴露给新账户", async (t) => {
  const { flow, host } = setup();
  t.mock.method(globalThis, "fetch", async (_input: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === "POST") throw new TypeError("controlled network failure");
    return reply(context("service"), 0);
  });
  await flow.openCreate("service");
  confirm(flow);
  await flow.submit();
  assert.equal(flow.pendingItems.length, 1);
  host.point = { ...host.point, userId: ids.other };
  assert.equal(flow.state, null);
  assert.equal(flow.pendingItems.length, 0);
  assert.equal(flow.dirty, false);
});

test("撤回回执时间不能核对时保留原标识，不把200误写为未提交", async (t) => {
  const { flow, host } = setup();
  const current = consent();
  host.currentConsents = [current];
  t.mock.method(globalThis, "fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === "POST")
      return Response.json({
        data: revoked(),
        meta: { ...meta, revision: 2, serverTime: "2026-12-01T08:00:00Z" },
      });
    if (String(input).includes("/policy"))
      return reply({
        ...context("service"),
        consentId: current.consentId,
        currentConsent: undefined,
        currentRevision: undefined,
      });
    if (String(input).includes("includeHistory=false")) return reply([current]);
    return reply(context("service", current), 1);
  });
  await flow.openRevoke(current);
  flow.edit("reason", "本次撤回原因");
  flow.edit("confirmed", true);
  await flow.submit();
  assert.equal(flow.state?.phase, "unknown");
  assert.equal(flow.state?.reason, "");
  assert.equal(flow.pending?.consentId, current.consentId);
  assert.equal(host.rejected, 0);
});
