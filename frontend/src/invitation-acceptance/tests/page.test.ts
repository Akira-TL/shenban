import assert from "node:assert/strict";
import { test, type TestContext } from "node:test";
import type { AcceptanceState } from "../contracts.ts";
import { InvitationAcceptancePage } from "../page.ts";
import { acceptanceResult } from "../view.ts";
import {
  binding,
  body,
  childId,
  family,
  familyId,
  invitationId,
  member,
  meta,
  operationId,
  organization,
  rejection,
  requestId,
  session,
  userId,
} from "./fixtures.ts";

const key = "shenban.invitation.acceptance.v1";
const path = "/invitations/accept";
const link = `${path}?role=admin&targetType=organization#invitationId=${invitationId}&token=${body.token}`;

function setup(t: TestContext, fetcher: typeof fetch, url = link) {
  const location = new URL(url, "https://example.invalid");
  const document = { hidden: false };
  const history = {
    replaceState(_state: unknown, _title: string, next: string) {
      location.href = new URL(next, location).href;
    },
  };
  for (const [property, value] of Object.entries({ document, location, history })) {
    const previous = Object.getOwnPropertyDescriptor(globalThis, property);
    Object.defineProperty(globalThis, property, { configurable: true, value });
    t.after(() => {
      if (previous) Object.defineProperty(globalThis, property, previous);
      else Reflect.deleteProperty(globalThis, property);
    });
  }
  t.after(() => sessionStorage.removeItem(key));
  t.mock.method(globalThis, "fetch", fetcher);
  let rendered: AcceptanceState | null = null;
  const page = new InvitationAcceptancePage((state) => {
    rendered = state;
  });
  return {
    page,
    location,
    document,
    state() {
      assert.ok(rendered);
      return rendered;
    },
  };
}

test("旧链接只预填。核验、勾选都不写入，取消或改动后需重新确认", async (t) => {
  const calls: string[] = [];
  const { page, location, state } = setup(t, async (url, init) => {
    calls.push(`${init?.method ?? "GET"} ${url}`);
    return Response.json(session);
  });
  await page.refresh();
  assert.equal(location.pathname + location.search + location.hash, path);
  assert.deepEqual(state().draft, { invitationId, token: body.token, proof: "", confirmed: false });
  assert.equal(state().result, null);
  page.edit({ proof: body.identityProofRef });
  await page.submit();
  page.edit({ confirmed: true });
  page.edit({ proof: "改过的合成核验编号" });
  assert.equal(state().draft.confirmed, false);
  await page.submit();
  page.cancel();
  assert.deepEqual(state().draft, { invitationId: "", token: "", proof: "", confirmed: false });
  assert.deepEqual(calls, ["GET /api/v1/me"]);
});

test("家庭接受后只展示本人的单次接受及新查询的关联，失权后重新核对只读", async (t) => {
  const calls: string[] = [];
  let linked = false;
  let submitted = "";
  const { page, state } = setup(t, async (url, init) => {
    calls.push(`${init?.method ?? "GET"} ${url}`);
    if (init?.method === "POST") {
      assert.deepEqual(JSON.parse(String(init.body)), body);
      submitted = new Headers(init.headers).get("Idempotency-Key") ?? "";
      linked = true;
      return Response.json({
        data: { ...family, operationId: submitted },
        meta: { ...meta, operationId: submitted },
      });
    }
    return Response.json({
      data: {
        ...session.data,
        roles: linked ? ["guardian"] : ["collaborator"],
        guardianChildIds: linked ? [requestId, childId] : [requestId],
      },
      meta: session.meta,
    });
  });
  await page.refresh();
  page.edit({ proof: body.identityProofRef });
  page.edit({ confirmed: true });
  await Promise.all([page.submit(), page.submit()]);
  assert.ok(submitted);
  assert.deepEqual(calls, [
    "GET /api/v1/me",
    "GET /api/v1/me",
    `POST /api/v1/invitations/${invitationId}/accept`,
    "GET /api/v1/me",
  ]);
  const result = acceptanceResult(state().result, state().session);
  assert.equal(result?.recordId, family.relationshipId);
  assert.equal(result?.operationId, submitted);
  assert.match(result?.status ?? "", /仍有/);
  for (const privateValue of [childId, familyId, requestId, body.identityProofRef, body.token])
    assert.ok(!JSON.stringify(result).includes(privateValue));
  assert.equal(sessionStorage.getItem(key), null);
  linked = false;
  await page.refresh();
  const revoked = acceptanceResult(state().result, state().session);
  assert.equal(revoked?.recordId, family.relationshipId);
  assert.match(revoked?.status ?? "", /查不到.*有效监护关联/);
  assert.equal(revoked?.scope, "");
  assert.equal(calls.filter((call) => call.startsWith("POST")).length, 1);
});

test("恢复旧机构操作后展示刚查到的成员状态与期限，不按旧回执恢复成员", async (t) => {
  sessionStorage.setItem(key, JSON.stringify(binding));
  let expired = false;
  const calls: string[] = [];
  const { page, state } = setup(
    t,
    async (url) => {
      calls.push(String(url));
      if (String(url).includes("acceptance-operations"))
        return Response.json({ data: organization, meta });
      const currentMember = expired
        ? { ...member, expiresAt: session.meta.serverTime }
        : { ...member, status: "suspended" };
      return Response.json({
        data: { ...session.data, memberships: [currentMember] },
        meta: session.meta,
      });
    },
    path,
  );
  await page.refresh();
  const result = acceptanceResult(state().result, state().session);
  assert.equal(result?.organizationId, organization.targetId);
  assert.match(result?.status ?? "", /已停用/);
  assert.deepEqual(calls, [
    "/api/v1/me",
    `/api/v1/invitation-acceptance-operations/${operationId}?invitationId=${invitationId}`,
    "/api/v1/me",
  ]);
  expired = true;
  await page.refresh();
  assert.match(acceptanceResult(state().result, state().session)?.status ?? "", /已到期/);
});

test("私有回执已读取但末次账号核对失效时，清除个人资料，仅原账号可再查", async (t) => {
  sessionStorage.setItem(key, JSON.stringify(binding));
  let calls = 0;
  const { page, state } = setup(
    t,
    async () => {
      calls++;
      if (calls === 1) return Response.json(session);
      if (calls === 2) return Response.json({ data: family, meta });
      return rejection(401, "SESSION_EXPIRED");
    },
    path,
  );
  await page.refresh();
  assert.equal(state().phase, "signedOut");
  assert.equal(state().session, null);
  assert.equal(state().result, null);
  assert.equal(state().canRetry, false);
  assert.deepEqual(JSON.parse(sessionStorage.getItem(key) ?? "null"), binding);
});

test("同一账号打开另一份明确的邀请时，不把上次机构接受显示为这次家庭接受", async (t) => {
  sessionStorage.setItem(key, JSON.stringify({ userId, invitationId: requestId, operationId }));
  const calls: string[] = [];
  const { page, state } = setup(t, async (url) => {
    calls.push(String(url));
    if (String(url).includes("acceptance-operations"))
      return Response.json({ data: { ...organization, invitationId: requestId }, meta });
    return Response.json(session);
  });
  await page.refresh();
  assert.deepEqual(calls, ["/api/v1/me"]);
  assert.equal(state().phase, "ready");
  assert.equal(state().result, null);
  assert.equal(state().draft.invitationId, invitationId);
  assert.ok(sessionStorage.getItem(key)?.includes(requestId));
});

test("接受被明确拒绝或过期时清除秘密，并给出适用于两类邀请的提示", async (t) => {
  let status = 410;
  const { page, state } = setup(t, async (_url, init) =>
    init?.method === "POST"
      ? rejection(status, status === 410 ? "RESOURCE_EXPIRED" : "GRANT_DENIED")
      : Response.json(session),
  );
  await page.refresh();
  for (const value of [410, 403]) {
    status = value;
    page.edit({ invitationId });
    page.edit({ token: body.token });
    page.edit({ proof: body.identityProofRef });
    page.edit({ confirmed: true });
    await page.submit();
    assert.equal(state().result, null);
    assert.equal(state().draft.token, "");
    assert.equal(state().draft.proof, "");
    assert.equal(state().canRetry, false);
    assert.equal(sessionStorage.getItem(key), null);
    assert.match(state().notice?.message ?? "", value === 410 ? /过期/ : /账号/);
    assert.doesNotMatch(state().notice?.message ?? "", /机构|儿童标识/);
  }
});

test("限流后用原键原内容重试，回执中断并隐藏后只查询本人原操作", async (t) => {
  const keys: string[] = [];
  let recovered = false;
  const { page, state, document } = setup(t, async (url, init) => {
    if (init?.method === "POST") {
      keys.push(new Headers(init.headers).get("Idempotency-Key") ?? "");
      assert.deepEqual(JSON.parse(String(init.body)), body);
      if (keys.length === 1) return rejection(429, "RATE_LIMITED");
      throw new TypeError("合成网络中断");
    }
    if (String(url).includes("acceptance-operations")) {
      assert.ok(recovered);
      return Response.json({
        data: { ...family, operationId: keys[0] },
        meta: { ...meta, operationId: keys[0] },
      });
    }
    return Response.json(session);
  });
  await page.refresh();
  page.edit({ proof: body.identityProofRef });
  page.edit({ confirmed: true });
  await page.submit();
  assert.equal(state().phase, "retryable");
  assert.equal(state().canRetry, true);
  assert.equal(sessionStorage.getItem(key), null);
  assert.equal(state().result, null);
  const first = keys[0];
  assert.ok(first);
  await page.submit(true);
  assert.deepEqual(keys, [first, first]);
  assert.deepEqual(JSON.parse(sessionStorage.getItem(key) ?? "null"), {
    invitationId,
    operationId: first,
    userId,
  });
  document.hidden = true;
  page.suspend();
  assert.equal(state().draft.token, "");
  assert.equal(state().draft.proof, "");
  assert.equal(state().session, null);
  await page.submit(true);
  recovered = true;
  document.hidden = false;
  await page.refresh();
  assert.equal(state().result?.operationId, first);
  assert.equal(sessionStorage.getItem(key), null);
  assert.deepEqual(keys, [first, first]);
});

test("收到回执后账号主体改变时，迟到的家庭接受记录不可见", async (t) => {
  let changed = false;
  const { page, state } = setup(t, async (_url, init) => {
    if (init?.method === "POST") {
      const operation = new Headers(init.headers).get("Idempotency-Key");
      changed = true;
      return Response.json({
        data: { ...family, operationId: operation },
        meta: { ...meta, operationId: operation },
      });
    }
    return Response.json(
      changed
        ? { data: { ...session.data, identitySubject: "另一个受控主体" }, meta: session.meta }
        : session,
    );
  });
  await page.refresh();
  page.edit({ proof: body.identityProofRef });
  page.edit({ confirmed: true });
  await page.submit();
  assert.equal(state().result, null);
  assert.equal(state().reference, null);
  assert.equal(state().draft.token, "");
  assert.match(state().notice?.message ?? "", /账号已改变/);
  assert.equal(sessionStorage.getItem(key), null);
});

test("确认前复查发现是儿童受限会话时清空表单，不发送接受", async (t) => {
  let reads = 0;
  const calls: string[] = [];
  const { page, state } = setup(t, async (url) => {
    calls.push(String(url));
    reads++;
    const data = reads === 1 ? session.data : { ...session.data, roles: ["child"] };
    return Response.json({ data, meta: session.meta });
  });
  await page.refresh();
  page.edit({ proof: body.identityProofRef });
  page.edit({ confirmed: true });
  await page.submit();
  assert.equal(state().phase, "restricted");
  assert.equal(state().draft.token, "");
  assert.equal(state().draft.proof, "");
  assert.equal(state().result, null);
  assert.deepEqual(calls, ["/api/v1/me", "/api/v1/me"]);
});

test("隐藏期间迟到的写回执无法进入页面，原操作仍可由本人查询", async (t) => {
  let reachedPost = () => {};
  let releasePost = () => {};
  const started = new Promise<void>((resolve) => {
    reachedPost = resolve;
  });
  const delayed = new Promise<void>((resolve) => {
    releasePost = resolve;
  });
  let original = "";
  const { page, state, document } = setup(t, async (url, init) => {
    if (String(url).endsWith("/me")) return Response.json(session);
    if (init?.method === "POST") {
      original = new Headers(init.headers).get("Idempotency-Key") ?? "";
      reachedPost();
      await delayed;
    }
    return Response.json({
      data: { ...family, operationId: original },
      meta: { ...meta, operationId: original },
    });
  });
  await page.refresh();
  page.edit({ proof: body.identityProofRef });
  page.edit({ confirmed: true });
  const pending = page.submit();
  await started;
  document.hidden = true;
  page.suspend();
  releasePost();
  await pending;
  assert.equal(state().session, null);
  assert.equal(state().result, null);
  assert.equal(state().draft.token, "");
  assert.deepEqual(JSON.parse(sessionStorage.getItem(key) ?? "null"), {
    invitationId,
    operationId: original,
    userId,
  });
  document.hidden = false;
  await page.refresh();
  assert.equal(state().result?.operationId, original);
});

test("仅含令牌的旧链接仍可手填邀请标识，查询参数不能补入核验编号或选择类型", async (t) => {
  sessionStorage.setItem(key, JSON.stringify(binding));
  const calls: string[] = [];
  const { page, state } = setup(
    t,
    async (url) => {
      calls.push(String(url));
      return Response.json(session);
    },
    `${path}?invitationId=${requestId}&targetType=family&identityProofRef=other#token=${body.token}`,
  );
  await page.refresh();
  assert.deepEqual(state().draft, {
    invitationId: "",
    token: body.token,
    proof: "",
    confirmed: false,
  });
  page.edit({ invitationId: requestId });
  assert.equal(state().draft.invitationId, requestId);
  assert.equal(state().result, null);
  assert.deepEqual(calls, ["/api/v1/me"]);
});

test("已经收到接受回执而当前账号读取失败时，仅恢复读取，不再次接受", async (t) => {
  let posts = 0;
  let offline = false;
  let original = "";
  const { page, state } = setup(t, async (url, init) => {
    if (init?.method === "POST") {
      posts++;
      original = new Headers(init.headers).get("Idempotency-Key") ?? "";
      offline = true;
    } else if (String(url).endsWith("/me")) {
      return offline ? rejection(503, "SERVICE_UNAVAILABLE") : Response.json(session);
    }
    return Response.json({
      data: { ...family, operationId: original },
      meta: { ...meta, operationId: original },
    });
  });
  await page.refresh();
  page.edit({ proof: body.identityProofRef });
  page.edit({ confirmed: true });
  await page.submit();
  assert.equal(state().phase, "error");
  assert.equal(state().session, null);
  assert.equal(state().result, null);
  assert.equal(state().canRetry, false);
  assert.match(state().notice?.message ?? "", /已收到接受记录/);
  await page.submit(true);
  offline = false;
  await page.refresh();
  assert.equal(state().result?.operationId, original);
  assert.equal(sessionStorage.getItem(key), null);
  assert.equal(posts, 1);
});
