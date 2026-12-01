import assert from "node:assert/strict";
import { test } from "node:test";
import { MemberInvitationError } from "../../member-invitations/http.ts";
import {
  createFamilyInvitation,
  readFamilyInvitation,
  readFamilyInvitationContext,
  readFamilyInvitationOperation,
  readFamilyInvitationPage,
} from "./client.ts";
import { binding, body, context, created, id, invitation, meta, reply } from "./fixtures.ts";

const invalid = (error: unknown): boolean =>
  error instanceof MemberInvitationError && error.kind === "contract";
const input = (error: unknown): boolean =>
  error instanceof MemberInvitationError && error.kind === "input";
const creation = {
  ...binding,
  body,
  context,
  idempotencyKey: id(8),
  csrfToken: "local-test-session",
};
const writeMeta = { ...meta, revision: 1, operationId: id(8) };

test("家庭邀请上下文精确绑定当前家庭和主监护，缺配置时保留真实不可用原因", async (t) => {
  const fetch = t.mock.method(globalThis, "fetch", async () => reply(context.data));
  assert.deepEqual((await readFamilyInvitationContext(binding)).data, context.data);
  const unavailable = {
    ...context.data,
    available: false,
    policyVersion: null,
    policyDigest: null,
    validUntil: null,
    provisional: null,
    rules: [],
    reason: "尚未配置受信服务",
  };
  fetch.mock.mockImplementation(async () => reply(unavailable));
  assert.equal((await readFamilyInvitationContext(binding)).data.available, false);
  fetch.mock.mockImplementation(async () => reply({ ...context.data, relationshipRevision: 2 }));
  await assert.rejects(readFamilyInvitationContext(binding), invalid);
  fetch.mock.mockImplementation(async () =>
    reply({ ...context.data, identitySubject: "不得公开" }),
  );
  await assert.rejects(readFamilyInvitationContext(binding), invalid);
});

test("当前列表与原操作历史分别校验，过期旧回执不能当作当前可接受", async (t) => {
  const fetch = t.mock.method(globalThis, "fetch", async () => reply([invitation]));
  assert.equal((await readFamilyInvitationPage(binding)).data.length, 1);
  const late = { ...meta, serverTime: "2026-12-01T10:00:01Z" };
  fetch.mock.mockImplementation(async () => reply(invitation, { ...late, revision: 1 }));
  await assert.rejects(
    readFamilyInvitation({ ...binding, invitationId: invitation.invitationId }),
    invalid,
  );
  fetch.mock.mockImplementation(async () =>
    reply(
      { ...invitation, status: "expired", effectiveStatus: "expired" },
      { ...late, revision: 1 },
    ),
  );
  assert.equal(
    (await readFamilyInvitation({ ...binding, invitationId: invitation.invitationId })).data.status,
    "expired",
  );
  fetch.mock.mockImplementation(async () =>
    reply(
      { operationId: id(8), childId: binding.childId, status: "completed", result: invitation },
      { ...late, revision: 1, operationId: id(8) },
    ),
  );
  assert.equal(
    (await readFamilyInvitationOperation({ ...binding, operationId: id(8) })).data.result.status,
    "invited",
  );
});

test("创建只发送已声明正文和真实提交键，未发送状态与分享链接如实返回", async (t) => {
  t.mock.method(globalThis, "fetch", async (url: RequestInfo | URL, options?: RequestInit) => {
    assert.equal(String(url), "/api/v1/family-invitations");
    assert.equal(options?.method, "POST");
    assert.equal(options?.credentials, "same-origin");
    assert.equal(new Headers(options?.headers).get("Idempotency-Key"), id(8));
    assert.equal(new Headers(options?.headers).get("X-CSRF-Token"), "local-test-session");
    const posted: unknown = JSON.parse(String(options?.body));
    assert.deepEqual(posted, body);
    return reply(created, writeMeta, 201);
  });
  const result = await createFamilyInvitation(creation);
  assert.equal(result.data.deliveryStatus, "not_sent");
  assert.equal(result.data.acceptancePath, created.acceptancePath);
});

test("提交政策摘要或版本与已核对内容不同则本次不发送", async (t) => {
  const fetch = t.mock.method(globalThis, "fetch", async () => reply(created, writeMeta, 201));
  for (const changed of [
    { ...body, policyDigest: "b".repeat(64) },
    { ...body, policyVersion: "v2" },
  ])
    await assert.rejects(createFamilyInvitation({ ...creation, body: changed }), input);
  assert.equal(fetch.mock.callCount(), 0);
});

test("跨家庭、篡改动作或危险分享地址的201保留未知结果", async (t) => {
  const fetch = t.mock.method(globalThis, "fetch", async () => reply(created, writeMeta, 201));
  for (const changed of [
    { ...created, familyId: id(10) },
    { ...created, scopes: ["child.read", "plan.write"] },
    { ...created, effectiveStatus: "blocked" },
    {
      ...created,
      status: "accepted",
      effectiveStatus: "accepted",
      acceptedBy: id(7),
      relationshipId: id(9),
    },
    {
      ...created,
      acceptancePath:
        "https://outside.invalid/invitations/accept#" +
        `invitationId=${invitation.invitationId}&token=${"t".repeat(43)}`,
    },
    { ...created, acceptancePath: `${created.acceptancePath}&role=primary` },
    { ...created, deliveryStatus: "delivered" },
  ]) {
    fetch.mock.mockImplementation(async () => reply(changed, writeMeta, 201));
    await assert.rejects(
      createFamilyInvitation(creation),
      (error: unknown) =>
        invalid(error) && error instanceof MemberInvitationError && error.outcomeUnknown,
    );
  }
});

test("原键历史创建回执已过期且不再给链接时，保留创建事实以便另查当前状态", async (t) => {
  t.mock.method(globalThis, "fetch", async () =>
    reply(
      { ...created, acceptancePath: null },
      { ...writeMeta, serverTime: "2026-12-01T10:00:01Z" },
      201,
    ),
  );
  const result = await createFamilyInvitation(creation);
  assert.equal(result.data.invitationId, invitation.invitationId);
  assert.equal(result.data.acceptancePath, null);
});

test("过期的创建回执不得仍提供可分享链接", async (t) => {
  t.mock.method(globalThis, "fetch", async () =>
    reply(created, { ...writeMeta, serverTime: "2026-12-01T10:00:01Z" }, 201),
  );
  await assert.rejects(
    createFamilyInvitation(creation),
    (error: unknown) =>
      invalid(error) && error instanceof MemberInvitationError && error.outcomeUnknown,
  );
});

test("发送前已取消和无效标识不调用网络", async (t) => {
  const fetch = t.mock.method(globalThis, "fetch", async () => reply(created, writeMeta, 201));
  const controller = new AbortController();
  controller.abort();
  await assert.rejects(
    createFamilyInvitation({ ...creation, signal: controller.signal }),
    (error: unknown) =>
      error instanceof MemberInvitationError && error.kind === "aborted" && !error.outcomeUnknown,
  );
  await assert.rejects(readFamilyInvitationContext({ ...binding, childId: "坏标识" }), input);
  assert.equal(fetch.mock.callCount(), 0);
});
