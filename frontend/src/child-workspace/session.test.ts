import assert from "node:assert/strict";
import { test } from "node:test";
import { resolveExpressionContext } from "../child-context/resolve.ts";
import { activateChildMode, readChildMode } from "./session.ts";

const childId = "864298a6-3a54-46c1-b3c6-7127fad07ba1";
const requestId = "282f9bc3-47ee-4356-bb87-71b22e4d4244";
const meta = {
  requestId,
  sessionId: "184c53cb-295b-4cc2-b73a-ca43830b4cd7",
  serverTime: "2026-12-02T06:00:00Z",
  sessionExpiresAt: "2026-12-02T07:00:00Z",
  csrfToken: "test-session-only",
};
const limited = {
  childId,
  nickname: "测试小星",
  timezone: "Asia/Shanghai",
  dataOrigin: "synthetic",
  capabilities: ["expression.text", "expression.phrase", "reading"],
};
const signal = () => new AbortController().signal;
const reply = (data: unknown) =>
  Response.json({ data, meta }, { headers: { "X-Request-ID": requestId } });

test("儿童会话重新打开表达首页后只使用已绑定孩子的最少资料", async (t) => {
  const seen: string[] = [];
  t.mock.method(globalThis, "fetch", async (input: RequestInfo | URL) => {
    seen.push(String(input));
    return reply(limited);
  });
  const resolved = await resolveExpressionContext(undefined, signal());
  assert.equal(resolved.boundChildId, childId);
  assert.equal(resolved.remainingMs, 3600000);
  assert.deepEqual(resolved.state, { kind: "ready", child: limited });
  await assert.rejects(resolveExpressionContext(requestId, signal()), /监护人已选择/);
  assert.deepEqual(seen, ["/api/v1/session/child", "/api/v1/session/child"]);
});

test("监护人未选孩子、儿童失权和未登录分别处理", async (t) => {
  const fetch = t.mock.method(globalThis, "fetch", async () => reply(null));
  assert.equal((await resolveExpressionContext(undefined, signal())).state.kind, "empty");
  fetch.mock.mockImplementation(async () => new Response(null, { status: 403 }));
  await assert.rejects(resolveExpressionContext(undefined, signal()));
  fetch.mock.mockImplementation(async () => new Response(null, { status: 401 }));
  assert.equal((await resolveExpressionContext(undefined, signal())).state.kind, "research");
  await assert.rejects(resolveExpressionContext(childId, signal()));
});

test("明确确认才切换，返回的孩子、有效期及最小字段必须一致", async (t) => {
  const fetch = t.mock.method(
    globalThis,
    "fetch",
    async (input: RequestInfo | URL, init?: RequestInit) => {
      assert.equal(String(input), "/api/v1/session/child");
      assert.equal(init?.credentials, "same-origin");
      assert.equal(init?.method, "POST");
      assert.equal(new Headers(init?.headers).get("X-CSRF-Token"), "synthetic-test");
      assert.deepEqual(JSON.parse(String(init?.body)), { childId, confirmed: true });
      return reply(limited);
    },
  );
  const result = await activateChildMode(childId, "synthetic-test", signal());
  assert.deepEqual(result.data, limited);
  fetch.mock.mockImplementation(async () => reply({ ...limited, childId: requestId }));
  await assert.rejects(activateChildMode(childId, "synthetic-test", signal()));
  fetch.mock.mockImplementation(async () => reply({ ...limited, guardianId: requestId }));
  await assert.rejects(readChildMode(signal()));
  fetch.mock.mockImplementation(async () =>
    Response.json(
      { data: limited, meta: { ...meta, sessionExpiresAt: meta.serverTime } },
      { headers: { "X-Request-ID": requestId } },
    ),
  );
  await assert.rejects(readChildMode(signal()));
});
