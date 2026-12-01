import assert from "node:assert/strict";
import { test } from "node:test";
import { isObject, isUuid } from "../../../../member-invitations/primitives.ts";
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

test("完整文档先读取，模型改进默认未确认，无日期不制造期限", async (t) => {
  const { flow, host } = setup();
  let posts = 0;
  t.mock.method(globalThis, "fetch", async (_input: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === "POST") {
      posts++;
      const body: unknown = JSON.parse(String(init.body));
      assert.ok(isObject(body) && "expiresAt" in body && body.expiresAt === null);
      assert.ok("purpose" in body && body.purpose === "model_improvement");
      const key = new Headers(init.headers).get("Idempotency-Key");
      assert.ok(isUuid(key));
      host.nextConsents = [consent("model_improvement")];
      return reply(consent("model_improvement"), 1, key, 201);
    }
    return reply(context("model_improvement"), 0);
  });
  await flow.openCreate("model_improvement");
  assert.equal(flow.state?.context?.documents[0]?.text, "完整第一段\n完整第二段\n撤回与保留说明");
  assert.equal(flow.state?.confirmed, false);
  assert.equal(flow.state?.expiresDate, "");
  await flow.submit();
  assert.equal(posts, 0);
  confirm(flow);
  await flow.submit();
  assert.equal(posts, 1);
  assert.equal(host.refreshes, 1);
  assert.equal(flow.state, null);
});

test("不可用政策只能重新读取，不能提交同意", async (t) => {
  const { flow } = setup();
  let posts = 0;
  t.mock.method(globalThis, "fetch", async (_input: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === "POST") posts++;
    return reply(context("voice_synthesis", null, false), 0);
  });
  await flow.openCreate("voice_synthesis");
  confirm(flow);
  await flow.submit();
  assert.equal(posts, 0);
  assert.equal(flow.state?.context?.available, false);
});

test("声线用途403仍由服务器本人证据门禁裁定，主监护有效时保留输入", async (t) => {
  const { flow, host } = setup();
  t.mock.method(globalThis, "fetch", async (_input: RequestInfo | URL, init?: RequestInit) =>
    init?.method === "POST" ? denied(403) : reply(context("voice_synthesis"), 0),
  );
  await flow.openCreate("voice_synthesis");
  confirm(flow);
  await flow.submit();
  assert.equal(host.rejected, 0);
  assert.ok(host.validations >= 3);
  assert.equal(flow.state?.phase, "error");
  assert.equal(flow.state?.code, "trusted-confirmation-ref");
  assert.equal(flow.pending, null);
  assert.match(flow.state?.notice?.message ?? "", /证据|用途/);
});

test("当前主监护核验失败时在发送写入前清理编辑器", async (t) => {
  const { flow, host } = setup();
  let posts = 0;
  t.mock.method(globalThis, "fetch", async (_input: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === "POST") posts++;
    return reply(context("recognition_adaptation"), 0);
  });
  await flow.openCreate("recognition_adaptation");
  confirm(flow);
  host.check = async () => false;
  await flow.submit();
  assert.equal(posts, 0);
  assert.equal(flow.state, null);
  assert.equal(flow.dirty, false);
  assert.equal(host.rejected, 1);
});

test("核对标识不能保存时不得先发送请求", async (t) => {
  const { flow, storage } = setup();
  let posts = 0;
  t.mock.method(globalThis, "fetch", async (_input: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === "POST") posts++;
    return reply(context("service"), 0);
  });
  await flow.openCreate("service");
  confirm(flow);
  storage.failWrite = true;
  await flow.submit();
  assert.equal(posts, 0);
  assert.match(flow.state?.notice?.message ?? "", /尚未发送/);
});

test("历史或已到期同意不能从列表发起撤回", async (t) => {
  const { flow, host } = setup();
  host.currentConsents = [consent()];
  const fetcher = t.mock.method(globalThis, "fetch", async () =>
    reply(context("service", consent()), 1),
  );
  await flow.openRevoke({ ...consent(), consentId: ids.other });
  const expired = { ...consent(), expiresAt: "2020-01-01T00:00:00Z" };
  host.currentConsents = [expired];
  await flow.openRevoke(expired);
  assert.equal(fetcher.mock.callCount(), 0);
  assert.equal(flow.state, null);
});

test("撤回必须主动确认并填写原因，必要服务撤回不撤掉管理资格", async (t) => {
  const { flow, host } = setup();
  const current = consent();
  host.currentConsents = [current];
  host.nextConsents = [revoked()];
  let posts = 0;
  t.mock.method(globalThis, "fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === "POST") {
      posts++;
      const value: unknown = JSON.parse(String(init.body));
      assert.ok(isObject(value) && "reason" in value && value.reason === "不再使用这一用途");
      assert.ok("expectedRevision" in value && value.expectedRevision === 1);
      return reply(revoked(), 2);
    }
    if (String(input).includes("/policy"))
      return reply({
        ...context("service"),
        consentId: current.consentId,
        childId: ids.child,
        currentConsent: undefined,
        currentRevision: undefined,
      });
    if (String(input).includes("includeHistory=false")) return reply([current]);
    return reply(context("service", current), 1);
  });
  await flow.openRevoke(current);
  await flow.submit();
  assert.equal(posts, 0);
  flow.edit("confirmed", true);
  flow.edit("reason", "   ");
  await flow.submit();
  assert.equal(posts, 0);
  flow.edit("reason", "不再使用这一用途");
  await flow.submit();
  assert.equal(posts, 1);
  assert.equal(host.rejected, 0);
  assert.ok(host.scope());
  assert.equal(flow.state, null);
  assert.match(host.state.notice?.message ?? "", /进度未知/);
});

test("响应元数据无法核对时保留原提交标识供查询", async (t) => {
  const { flow } = setup();
  let posts = 0;
  t.mock.method(globalThis, "fetch", async (_input: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === "POST") {
      posts++;
      return Response.json(
        {
          data: consent(),
          meta: { ...meta, revision: 1, operationId: ids.other, privateText: "错误字段" },
        },
        { status: 201 },
      );
    }
    return reply(context("service"), 0);
  });
  await flow.openCreate("service");
  confirm(flow);
  await flow.submit();
  assert.equal(posts, 1);
  assert.equal(flow.state?.phase, "unknown");
  assert.ok(flow.pending);
  assert.equal(flow.state?.code, "");
});

test("会话401清空敏感输入并交由工作区清理身份", async (t) => {
  const { flow, host, storage } = setup();
  t.mock.method(globalThis, "fetch", async (_input: RequestInfo | URL, init?: RequestInit) =>
    init?.method === "POST" ? denied(401) : reply(context("service"), 0),
  );
  await flow.openCreate("service");
  confirm(flow);
  await flow.submit();
  assert.equal(host.rejected, 1);
  assert.equal(flow.state, null);
  assert.equal(flow.dirty, false);
  assert.equal(storage.length, 0);
});

test("历史文档不可用不强迫重新同意，仍可撤回已核对的当前用途", async (t) => {
  const { flow, host } = setup();
  const current = consent();
  host.currentConsents = [current];
  host.nextConsents = [revoked()];
  let posts = 0;
  t.mock.method(globalThis, "fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === "POST") {
      posts++;
      return reply(revoked(), 2);
    }
    if (String(input).includes("/policy"))
      return new Response("temporarily unavailable", { status: 503 });
    return reply([current]);
  });
  await flow.openRevoke(current);
  assert.equal(flow.state?.revokeVerified, true);
  assert.equal(flow.state?.snapshot, null);
  flow.edit("reason", "独立撤回用途");
  flow.edit("confirmed", true);
  await flow.submit();
  assert.equal(posts, 1);
  assert.equal(host.refreshes, 1);
  assert.equal(host.rejected, 0);
});
