import assert from "node:assert/strict";
import { test } from "node:test";
import { id } from "../../family-invitations/fixtures.ts";
import { forget, pendingFor, remember } from "../pending.ts";
import { RevocationFlow } from "../flow.ts";
import {
  afterInvitation,
  afterMember,
  confirm,
  deferred,
  failure,
  invitation,
  member,
  operation,
  original,
  page,
  reply,
  scope,
  setup,
} from "./fixtures.ts";

test("原因与确认缺一不可，取消、主监护自撤销和本地写失败都不会发出请求", async (t) => {
  const { flow, host, storage } = setup(t);
  const http = t.mock.method(globalThis, "fetch", async () => {
    throw new Error("不应发送");
  });
  flow.open({ ...member, role: "primary" });
  assert.equal(Boolean(flow.state), false);
  assert.match(host.state.notice?.message ?? "", /其他成员/);
  flow.open(invitation);
  const form = flow.state;
  assert.ok(form);
  form.confirmed = true;
  form.reason = "  ";
  await flow.submit();
  form.reason = "真实原因";
  form.confirmed = false;
  await flow.submit();
  form.confirmed = true;
  storage.failWrite = true;
  await flow.submit();
  assert.match(form.notice?.message ?? "", /尚未发送/);
  assert.equal(form.reason, "真实原因");
  flow.close();
  assert.equal(form.reason, "");
  assert.equal(form.confirmed, false);
  assert.equal(storage.length, 0);
  assert.equal(http.mock.callCount(), 0);
});

test("409版本冲突保留原因，单独读取新版本，重新勾选前不会再写", async (t) => {
  const { flow, reloads } = setup(t);
  const versions: Array<{ readonly expectedRevision: number; readonly key: string | null }> = [];
  const current = { ...invitation, revision: 4 };
  const after = { ...afterInvitation, revision: 5 };
  t.mock.method(globalThis, "fetch", async (_url: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === "GET") return versions.length === 1 ? reply(current, 4) : reply(after, 5);
    const key = new Headers(init?.headers).get("Idempotency-Key");
    const body: unknown = JSON.parse(String(init?.body));
    assert.ok(
      typeof body === "object" &&
        body &&
        "expectedRevision" in body &&
        typeof body.expectedRevision === "number",
    );
    versions.push({ key, expectedRevision: body.expectedRevision });
    return versions.length === 1 ? failure(409, "REVISION_CONFLICT", 4) : reply(after, 5, key);
  });
  confirm(flow, invitation);
  await flow.submit();
  assert.match(flow.state?.notice?.message ?? "", /版本冲突.*版本 4/);
  assert.equal(flow.state?.reason.trim(), "本次测试的私有原因");
  assert.equal(flow.state?.confirmed, false);
  assert.equal(flow.pending, null);
  await flow.submit();
  assert.equal(versions.length, 1);
  assert.ok(flow.state);
  flow.state.confirmed = true;
  await flow.submit();
  assert.deepEqual(
    versions.map((item) => item.expectedRevision),
    [1, 4],
  );
  assert.notEqual(versions[0]?.key, versions[1]?.key);
  assert.equal(flow.state, null);
  assert.equal(reloads(), 2);
});

test("明确的422保留可修改草稿，权限拒绝清空对象和原因", async (t) => {
  const { flow, host } = setup(t);
  const http = t.mock.method(globalThis, "fetch", async () => failure(422, "VALIDATION_FAILED"));
  confirm(flow, member);
  const draft = flow.state;
  await flow.submit();
  assert.equal(flow.state?.mode, "edit");
  assert.equal(flow.state?.confirmed, false);
  assert.equal(flow.pending, null);
  assert.ok(flow.state);
  flow.state.confirmed = true;
  http.mock.mockImplementation(async () => failure(403, "GRANT_DENIED"));
  await flow.submit();
  assert.equal(flow.state, null);
  assert.equal(draft?.reason, "");
  assert.match(host.state.notice?.message ?? "", /当前账号无法/);
});

test("写入未知只存标识，刷新后按原键查历史，再逐页读取当前成员", async (t) => {
  const { flow, host, storage, fresh, reloads } = setup(t);
  const paths: string[] = [];
  let posts = 0;
  const http = t.mock.method(
    globalThis,
    "fetch",
    async (url: RequestInfo | URL, init?: RequestInit) => {
      paths.push(String(url));
      assert.equal(init?.method, "POST");
      posts++;
      throw new TypeError("测试网络中断");
    },
  );
  confirm(flow, member);
  await Promise.all([flow.submit(), flow.submit()]);
  assert.equal(posts, 1);
  const entry = flow.pending;
  assert.ok(entry);
  assert.match(flow.state?.notice?.message ?? "", /原提交结果尚未确认/);
  const key = storage.key(0);
  assert.ok(key);
  const raw: unknown = JSON.parse(storage.getItem(key) ?? "null");
  assert.deepEqual(raw, [
    {
      kind: "relationship",
      targetId: member.relationshipId,
      operationId: entry.operationId,
      expectedRevision: 1,
    },
  ]);
  flow.close();
  const restored = fresh();
  const latest = {
    ...member,
    displayName: "当前成员名称",
    revision: 3,
    updatedAt: "2026-12-01T08:00:45Z",
  };
  http.mock.mockImplementation(async (url: RequestInfo | URL, init?: RequestInit) => {
    paths.push(String(url));
    assert.equal(init?.method, "GET");
    if (String(url).includes("family-relationship-operations/"))
      return operation(entry, afterMember);
    assert.match(String(url), /includeHistory=true/);
    if (String(url).includes("cursor=second")) return page([latest]);
    return page([{ ...member, relationshipId: id(41), guardianId: id(42) }], "second");
  });
  await restored.queryPending();
  assert.equal(paths.length, 4);
  assert.match(
    host.state.notice?.message ?? "",
    /原关系撤销回执（版本 2）.*当前成员名称.*已验证（版本 3）/,
  );
  assert.equal(restored.pending, null);
  assert.equal(storage.length, 0);
  assert.equal(reloads(), 1);
});

test("已拿到回执但当前事实读取失败，仍提供原操作恢复且不会重发", async (t) => {
  const { flow, host } = setup(t);
  let sent = 0;
  const http = t.mock.method(
    globalThis,
    "fetch",
    async (_url: RequestInfo | URL, init?: RequestInit) => {
      if (init?.method === "POST") {
        sent++;
        return reply(afterInvitation, 2, new Headers(init.headers).get("Idempotency-Key"));
      }
      return failure(503, "SERVICE_UNAVAILABLE");
    },
  );
  confirm(flow, invitation);
  await flow.submit();
  const entry = flow.pending;
  assert.ok(entry);
  assert.match(flow.state?.notice?.message ?? "", /已核对原邀请撤回回执.*当前状态尚未核实/);
  assert.equal(flow.state?.reason, "");
  http.mock.mockImplementation(async (url: RequestInfo | URL, init?: RequestInit) => {
    assert.equal(init?.method, "GET");
    return String(url).includes("-operations/")
      ? operation(entry, afterInvitation)
      : reply(afterInvitation, 2);
  });
  await flow.queryPending();
  assert.equal(flow.pending, null);
  assert.match(host.state.notice?.message ?? "", /现查.*已撤回/);
  assert.equal(sent, 1);
});

test("原操作404与当前版本各自核对，只有显式再次提交才使用原键重试", async (t) => {
  const { flow } = setup(t);
  const entry = original(invitation);
  remember(scope, entry);
  let writes = 0;
  const http = t.mock.method(
    globalThis,
    "fetch",
    async (url: RequestInfo | URL, init?: RequestInit) => {
      assert.equal(init?.method, "GET");
      return String(url).includes("-operations/")
        ? failure(404, "RESOURCE_NOT_FOUND")
        : reply(invitation, 1);
    },
  );
  await flow.queryPending();
  assert.match(flow.state?.notice?.message ?? "", /尚未查到.*现查.*待接受/);
  assert.equal(flow.state?.mode, "retry");
  assert.equal(flow.state?.confirmed, false);
  assert.deepEqual(flow.pending, entry);
  await flow.submit();
  assert.equal(http.mock.callCount(), 2);
  assert.ok(flow.state);
  flow.state.reason = "原原因";
  flow.state.confirmed = true;
  http.mock.mockImplementation(async (_url: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === "GET") return reply(afterInvitation, 2);
    assert.equal(new Headers(init?.headers).get("Idempotency-Key"), entry.operationId);
    writes++;
    return reply(afterInvitation, 2, entry.operationId);
  });
  await flow.submit();
  assert.equal(writes, 1);
  assert.equal(flow.pending, null);
});

test("原操作未找到且当前已经撤回，保留原标识，不归功于本次提交", async (t) => {
  const { flow, host } = setup(t);
  const entry = original(invitation);
  remember(scope, entry);
  t.mock.method(globalThis, "fetch", async (url: RequestInfo | URL) =>
    String(url).includes("-operations/")
      ? failure(404, "RESOURCE_NOT_FOUND")
      : reply(afterInvitation, 2),
  );
  await flow.queryPending();
  assert.match(host.state.notice?.message ?? "", /尚未查到.*现查.*已撤回.*标识已保留/);
  assert.deepEqual(flow.pending, entry);
  assert.equal(flow.state, null);
});

test("显式重试前标识被替换，即使对象和版本相同也不能改用另一个键", async (t) => {
  const { flow } = setup(t);
  const entry = original(invitation);
  remember(scope, entry);
  const http = t.mock.method(globalThis, "fetch", async (url: RequestInfo | URL) =>
    String(url).includes("-operations/")
      ? failure(404, "RESOURCE_NOT_FOUND")
      : reply(invitation, 1),
  );
  await flow.queryPending();
  assert.ok(flow.state);
  flow.state.reason = "原原因";
  flow.state.confirmed = true;
  forget(scope, entry);
  remember(scope, { ...entry, operationId: id(94) });
  await flow.submit();
  assert.equal(http.mock.callCount(), 2);
  assert.match(flow.state.notice?.message ?? "", /标识已变化.*尚未发送/);
});

test("待核对记录按账号和孩子隔离，两类操作各查各的端点", async (t) => {
  const { flow, host } = setup(t);
  const one = original(invitation);
  const two = { ...original(member), operationId: id(22) };
  remember(scope, one);
  remember(scope, two);
  for (const change of [{ childId: id(93) }, { userId: id(93) }]) {
    host.point = { ...scope, ...change };
    assert.equal(flow.pending, null);
  }
  host.point = { ...scope, sessionId: id(91), generation: 5 };
  assert.equal(flow.pending?.operationId, one.operationId);
  const calls: string[] = [];
  t.mock.method(globalThis, "fetch", async (url: RequestInfo | URL, init?: RequestInit) => {
    assert.equal(init?.method, "GET");
    const path = String(url);
    calls.push(path);
    if (path.endsWith("family-invitation-revocation-operations/" + one.operationId))
      return operation(one, afterInvitation);
    if (path.endsWith("family-relationship-operations/" + two.operationId))
      return operation(two, afterMember);
    if (path.includes("/family-members?")) return page([afterMember]);
    return reply(afterInvitation, 2);
  });
  await flow.queryPending();
  assert.equal(calls.length, 4);
  assert.deepEqual(pendingFor(scope), []);
});

test("切换前已发出的迟到响应不刷新新上下文，重验时关闭不会发送", async (t) => {
  const { flow, host, reloads } = setup(t);
  const posted = deferred<void>();
  const response = deferred<Response>();
  const http = t.mock.method(globalThis, "fetch", async () => {
    posted.resolve();
    return response.promise;
  });
  confirm(flow, member);
  const draft = flow.state;
  const sending = flow.submit();
  await posted.promise;
  const entry = flow.pending;
  assert.ok(entry);
  host.point = { ...scope, childId: id(66), generation: 2 };
  assert.equal(flow.state, null);
  assert.equal(flow.pending, null);
  assert.equal(draft?.reason, "");
  host.point = { ...scope, generation: 3 };
  response.resolve(reply(afterMember, 2, entry.operationId));
  await sending;
  assert.deepEqual(flow.pending, entry);
  assert.equal(reloads(), 0);
  const wait = deferred<boolean>();
  host.check = () => wait.promise;
  confirm(flow, invitation);
  const second = flow.submit();
  flow.close();
  wait.resolve(true);
  await second;
  assert.equal(http.mock.callCount(), 1);
  assert.deepEqual(pendingFor(scope), [entry]);
});

test("共享弹窗在主监护重验期间被替换，旧确认不能再发出写请求", async (t) => {
  const { host, storage } = setup(t);
  const gate = deferred<boolean>();
  let visible = true;
  host.check = () => gate.promise;
  const flow = new RevocationFlow(
    host,
    async () => {},
    () => {},
    () => visible,
  );
  const http = t.mock.method(globalThis, "fetch", async () => {
    throw new Error("不应发送");
  });
  confirm(flow, member);
  const saving = flow.submit();
  visible = false;
  gate.resolve(true);
  await saving;
  assert.equal(http.mock.callCount(), 0);
  assert.equal(storage.length, 0);
  assert.equal(flow.state, null);
});
