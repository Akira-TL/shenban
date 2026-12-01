import assert from "node:assert/strict";
import { test } from "node:test";
import { acceptInvitation, readAcceptanceOperation } from "../src/invitation-acceptance/client.ts";
import { MemberInvitationError } from "../src/member-invitations/http.ts";
import {
  acceptMemberInvitation,
  readInvitationAcceptanceOperation,
} from "../src/member-invitations/index.ts";

import {
  binding,
  body,
  childId,
  family,
  invitationId,
  meta,
  operationId,
  organization,
  rejection,
  requestId,
} from "../src/invitation-acceptance/tests/fixtures.ts";

test("受邀人通过共享接口确认家庭邀请，只提交令牌和核验引用", async (t) => {
  const fetcher = t.mock.method(
    globalThis,
    "fetch",
    async (url: RequestInfo | URL, init?: RequestInit) => {
      assert.equal(url, `/api/v1/invitations/${invitationId}/accept`);
      assert.equal(init?.method, "POST");
      assert.deepEqual(JSON.parse(String(init?.body)), body);
      const headers = new Headers(init?.headers);
      assert.equal(headers.get("Idempotency-Key"), operationId);
      assert.equal(headers.get("X-CSRF-Token"), "test-csrf");
      assert.equal(headers.has("X-Organization-ID"), false);
      return Response.json({ data: family, meta });
    },
  );
  const reply = await acceptInvitation(binding, body, "test-csrf");
  assert.deepEqual(reply.data, family);
  assert.equal(fetcher.mock.callCount(), 1);
});

test("私有查询拒绝把另一人的创建事实或已变更的关系版本当作原家庭接受记录", async (t) => {
  let data: object = family;
  t.mock.method(globalThis, "fetch", async () => Response.json({ data, meta }));
  for (const changed of [
    { createdBy: requestId },
    { relationshipRevision: 2 },
    { createdAt: "2026-12-01T13:59:59Z" },
    { updatedAt: "2026-12-01T14:00:00.123455Z" },
  ]) {
    data = { ...family, ...changed };
    await assert.rejects(
      readAcceptanceOperation(binding),
      (error: unknown) =>
        error instanceof MemberInvitationError &&
        error.kind === "contract" &&
        !error.outcomeUnknown,
    );
  }
});

test("两类本人原操作只按邀请与操作标识读取，不发送秘密或机构选择", async (t) => {
  let data: object = family;
  const fetcher = t.mock.method(
    globalThis,
    "fetch",
    async (url: RequestInfo | URL, init?: RequestInit) => {
      assert.equal(
        url,
        `/api/v1/invitation-acceptance-operations/${operationId}?invitationId=${invitationId}`,
      );
      assert.equal(init?.method, "GET");
      assert.equal(init.body, undefined);
      assert.equal(init.cache, "no-store");
      assert.equal(init.credentials, "same-origin");
      assert.deepEqual([...new Headers(init.headers).keys()], ["accept"]);
      return Response.json({ data, meta });
    },
  );
  assert.deepEqual((await readAcceptanceOperation(binding)).data, family);
  data = organization;
  assert.deepEqual((await readAcceptanceOperation(binding)).data, organization);
  assert.deepEqual(
    (await readInvitationAcceptanceOperation(invitationId, operationId)).data,
    organization,
  );
  assert.equal(fetcher.mock.callCount(), 3);
});

test("机构旧客户端和受邀页面对同一机构接受回执保持兼容", async (t) => {
  t.mock.method(globalThis, "fetch", async () => Response.json({ data: organization, meta }));
  const legacy = await acceptMemberInvitation(invitationId, body, operationId, "test-csrf");
  assert.deepEqual(await acceptInvitation(binding, body, "test-csrf"), legacy);
});

test("混合分支、错操作、错账号、危险范围及未来的接受时间不能确认写入", async (t) => {
  let data: object = family;
  let metadata: object = meta;
  t.mock.method(globalThis, "fetch", async () => Response.json({ data, meta: metadata }));
  for (const invalid of [
    { ...family, targetType: "organization" },
    { ...family, membershipId: organization.membershipId },
    { ...organization, relationshipId: family.relationshipId },
    { ...family, targetId: childId },
    { ...family, acceptedBy: requestId, createdBy: requestId },
    { ...family, operationId: requestId },
    { ...family, invitationId: requestId },
    { ...family, scopes: ["child.read", "audio.read"] },
    { ...family, scopes: ["child.read", "*"] },
    { ...family, scopes: ["progress.read"] },
    { ...family, identityProofRef: body.identityProofRef },
    { ...family, dataOrigin: "other" },
  ]) {
    data = invalid;
    await assert.rejects(
      acceptInvitation(binding, body, "test-csrf"),
      (error: unknown) =>
        error instanceof MemberInvitationError && error.kind === "contract" && error.outcomeUnknown,
    );
  }
  data = family;
  for (const invalid of [
    { ...meta, operationId: requestId },
    { ...meta, revision: 3 },
    { ...meta, serverTime: "2026-12-01T14:00:00.123455Z" },
  ]) {
    metadata = invalid;
    await assert.rejects(
      acceptInvitation(binding, body, "test-csrf"),
      (error: unknown) => error instanceof MemberInvitationError && error.outcomeUnknown,
    );
  }
});

test("拒绝类型、角色等额外正文字段与无效编号，提前取消时不发送", async (t) => {
  const fetcher = t.mock.method(globalThis, "fetch");
  for (const invalid of [
    { ...body, targetType: "family" },
    { ...body, role: "guardian" },
    { ...body, childId },
    { ...body, identityProofRef: " 多余空格" },
  ]) {
    await assert.rejects(
      acceptInvitation(binding, invalid, "test-csrf"),
      (error: unknown) =>
        error instanceof MemberInvitationError && error.kind === "input" && !error.outcomeUnknown,
    );
  }
  await assert.rejects(
    acceptInvitation(binding, body, "test-csrf", AbortSignal.abort()),
    (error: unknown) =>
      error instanceof MemberInvitationError && error.kind === "aborted" && !error.outcomeUnknown,
  );
  assert.equal(fetcher.mock.callCount(), 0);
});

test("真实状态码区分已拒绝的接受与结果未知，失权及过期不转成成功", async (t) => {
  let status = 410;
  let code = "RESOURCE_EXPIRED";
  t.mock.method(globalThis, "fetch", async () => rejection(status, code));
  for (const [httpStatus, apiCode, unknown] of [
    [410, "RESOURCE_EXPIRED", false],
    [403, "GRANT_DENIED", false],
    [409, "STATE_TRANSITION_INVALID", false],
    [503, "SERVICE_UNAVAILABLE", true],
  ] as const) {
    status = httpStatus;
    code = apiCode;
    await assert.rejects(
      acceptInvitation(binding, body, "test-csrf"),
      (error: unknown) =>
        error instanceof MemberInvitationError &&
        error.status === status &&
        error.outcomeUnknown === unknown,
    );
  }
});
