import assert from "node:assert/strict";
import { test } from "node:test";
import type { MemberInvitationError } from "../../member-invitations/http.ts";
import type { AuditScope } from "./contracts.ts";
import { AuditDetailLoader } from "./controller.ts";
import { detail, event, failure, ids, reply, response, scope } from "./fixtures.ts";

function pendingResponse() {
  let resolve: (response: Response) => void = () => {
    throw new Error("等待对象未初始化");
  };
  const promise = new Promise<Response>((accept) => {
    resolve = accept;
  });
  return { promise, resolve };
}

function setup() {
  let current: AuditScope | null = scope;
  let expired: MemberInvitationError | null = null;
  const loader = new AuditDetailLoader({
    scope: () => current,
    changed: () => {},
    expired: (error) => {
      expired = error;
    },
  });
  return {
    loader,
    setScope: (value: AuditScope | null) => {
      current = value;
    },
    expired: () => expired,
  };
}

test("选择事件后先清除旧详情，再显示正在读取与真实快照", async (t) => {
  const delayed = pendingResponse();
  t.mock.method(globalThis, "fetch", async () => delayed.promise);
  const { loader } = setup();
  const loading = loader.open(event);
  const initial = loader.state;
  assert.equal(initial?.phase, "loading");
  assert.equal(initial && "reply" in initial, false);
  delayed.resolve(response());
  await loading;
  const complete = loader.state;
  assert.equal(complete?.phase, "ready");
  if (complete?.phase === "ready")
    assert.equal(complete.reply.data.permissionChange?.after.role, "reviewer");
});

test("先后查看两条记录，旧请求迟到不能覆盖新选择", async (t) => {
  const delayed = pendingResponse();
  const second = { ...event, auditId: ids.other };
  let first = true;
  t.mock.method(globalThis, "fetch", async () => {
    if (first) {
      first = false;
      return delayed.promise;
    }
    return response({ ...reply, data: { ...detail, event: second } });
  });
  const { loader } = setup();
  const old = loader.open(event);
  await loader.open(second);
  assert.equal(loader.state?.event.auditId, ids.other);
  delayed.resolve(response());
  await old;
  assert.equal(loader.state?.phase, "ready");
  assert.equal(loader.state?.event.auditId, ids.other);
});

test("取消读取立即清空详情，迟到响应不能重新打开", async (t) => {
  const delayed = pendingResponse();
  let signal: AbortSignal | null | undefined;
  t.mock.method(globalThis, "fetch", async (_input: RequestInfo | URL, init?: RequestInit) => {
    signal = init?.signal;
    return delayed.promise;
  });
  const { loader } = setup();
  const loading = loader.open(event);
  loader.close();
  assert.equal(signal?.aborted, true);
  assert.equal(loader.state, null);
  delayed.resolve(response());
  await loading;
  assert.equal(loader.state, null);
});

const scopeChanges: readonly { readonly name: string; readonly scope: AuditScope | null }[] = [
  { name: "切换机构", scope: { ...scope, orgId: ids.other } },
  { name: "切换账号", scope: { ...scope, userId: ids.other } },
  { name: "替换会话", scope: { ...scope, sessionId: ids.audit } },
  { name: "切换身份来源", scope: { ...scope, identityProvider: "other-provider" } },
  { name: "切换身份主体", scope: { ...scope, identitySubject: "other-subject" } },
  { name: "成员资格变更", scope: { ...scope, membershipRevision: 2 } },
  { name: "替换成员资格", scope: { ...scope, membershipId: ids.other } },
  { name: "关闭审计或资格到期", scope: null },
];

for (const changed of scopeChanges) {
  test(`${changed.name}后不保留详情或接纳旧响应`, async (t) => {
    const delayed = pendingResponse();
    t.mock.method(globalThis, "fetch", async () => delayed.promise);
    const state = setup();
    const loading = state.loader.open(event);
    state.setScope(changed.scope);
    assert.equal(state.loader.state, null);
    delayed.resolve(response());
    await loading;
    assert.equal(state.loader.state, null);
    assert.equal(state.expired(), null);
  });
}

test("完成读取后换账号也立即清除已保存详情", async (t) => {
  t.mock.method(globalThis, "fetch", async () => response());
  const state = setup();
  await state.loader.open(event);
  assert.equal(state.loader.state?.phase, "ready");
  state.setScope({ ...scope, userId: ids.other });
  assert.equal(state.loader.state, null);
});

for (const status of [403, 404] as const) {
  test(`权限拒绝${status}清除原快照并显示明确错误`, async (t) => {
    let denied = false;
    t.mock.method(globalThis, "fetch", async () => (denied ? failure(status) : response()));
    const { loader } = setup();
    await loader.open(event);
    const initial = loader.state;
    assert.equal(initial?.phase, "ready");
    denied = true;
    await loader.open(event);
    const rejected = loader.state;
    assert.equal(rejected?.phase, "denied");
    assert.equal(rejected && "reply" in rejected, false);
    if (rejected?.phase === "denied") assert.match(rejected.message, /权限|范围/);
  });
}

test("服务失败后明确重新读取可恢复，失败期间不保留旧快照", async (t) => {
  let broken = true;
  t.mock.method(globalThis, "fetch", async () => (broken ? failure(503) : response()));
  const { loader } = setup();
  await loader.open(event);
  assert.equal(loader.state?.phase, "error");
  broken = false;
  await loader.open(event);
  assert.equal(loader.state?.phase, "ready");
});

test("当前请求401清除详情并交给现有页面处理登录失效", async (t) => {
  t.mock.method(globalThis, "fetch", async () => failure(401));
  const state = setup();
  await state.loader.open(event);
  assert.equal(state.loader.state, null);
  assert.equal(state.expired()?.status, 401);
});

for (const status of [403, 404] as const) {
  test(`权限拒绝${status}通知工作区清理并移除历史详情`, async (t) => {
    t.mock.method(globalThis, "fetch", async () => failure(status));
    const denied: number[] = [];
    const loader = new AuditDetailLoader({
      scope: () => scope,
      changed: () => {},
      expired: () => {},
      denied: (error: MemberInvitationError) => denied.push(error.status),
    });
    await loader.open(event);
    assert.deepEqual(denied, [status]);
    assert.equal(loader.state, null);
  });
}

test("旧请求迟到401不能使新选择失效", async (t) => {
  const delayed = pendingResponse();
  let first = true;
  t.mock.method(globalThis, "fetch", async () => {
    if (first) {
      first = false;
      return delayed.promise;
    }
    return response();
  });
  const state = setup();
  const old = state.loader.open(event);
  await state.loader.open(event);
  delayed.resolve(failure(401));
  await old;
  assert.equal(state.loader.state?.phase, "ready");
  assert.equal(state.expired(), null);
});

test("详情中的历史操作者与列表不同，拒绝展示快照", async (t) => {
  t.mock.method(globalThis, "fetch", async () =>
    response({
      ...reply,
      data: { ...detail, event: { ...event, actorId: ids.other } },
    }),
  );
  const { loader } = setup();
  await loader.open(event);
  assert.equal(loader.state?.phase, "error");
  assert.equal(loader.state && "reply" in loader.state, false);
});
