import assert from "node:assert/strict";
import { test } from "node:test";
import { MemberInvitationError } from "../../../member-invitations/http.ts";
import { id } from "../../family-invitations/fixtures.ts";
import { readRevocationOperation, writeRevocation } from "../client.ts";
import {
  afterInvitation,
  afterMember,
  binding,
  invitation,
  member,
  now,
  operation,
  original,
  reply,
} from "./fixtures.ts";

test("两类撤销各自使用真实的资源路径、200响应、原版本和同源写头", async (t) => {
  for (const [target, after, path] of [
    [member, afterMember, "guardian-relationships"],
    [invitation, afterInvitation, "family-invitations"],
  ] as const) {
    const entry = original(target);
    const fetcher = t.mock.method(
      globalThis,
      "fetch",
      async (url: RequestInfo | URL, init?: RequestInit) => {
        assert.equal(
          String(url),
          `/api/v1/children/${binding.childId}/${path}/${entry.targetId}/revoke`,
        );
        assert.equal(init?.method, "POST");
        assert.equal(init.credentials, "same-origin");
        assert.equal(init.cache, "no-store");
        assert.equal(init.redirect, "error");
        assert.equal(new Headers(init.headers).get("Idempotency-Key"), entry.operationId);
        assert.equal(new Headers(init.headers).get("X-CSRF-Token"), "test-csrf");
        assert.equal(init.body, JSON.stringify({ reason: "é", expectedRevision: 1 }));
        return reply(after, 2, entry.operationId);
      },
    );
    assert.deepEqual(
      (await writeRevocation(binding, target, entry, " e\u0301 ", "test-csrf", now)).data,
      after,
    );
    fetcher.mock.restore();
  }
});

test("主监护本人、非当前孩子或家庭、过期及已接受、错误类型或版本均在发出前拒绝", async (t) => {
  const fetcher = t.mock.method(globalThis, "fetch", async () => {
    throw new Error("不应发送");
  });
  const badTargets = [
    { ...member, role: "primary" as const },
    { ...member, guardianId: binding.guardianId },
    { ...member, relationshipId: binding.relationshipId },
    { ...member, childId: id(88) },
    { ...member, relationshipStatus: "pending" as const },
    { ...member, verifiedAt: "2027-01-01T00:00:00Z" },
    { ...invitation, familyId: id(80) },
    { ...invitation, inviterId: id(80) },
    { ...invitation, expiresAt: "2026-12-01T08:00:00Z" },
    { ...invitation, status: "accepted" as const },
    { ...member, evidenceRef: "私有字段" },
  ];
  for (const target of badTargets)
    await assert.rejects(writeRevocation(binding, target, original(target), "原因", "csrf", now));
  for (const reason of [" ", "\u0000", "字".repeat(2001)])
    await assert.rejects(writeRevocation(binding, member, original(member), reason, "csrf", now));
  await assert.rejects(writeRevocation(binding, invitation, original(member), "原因", "csrf", now));
  await assert.rejects(
    writeRevocation(
      binding,
      member,
      { ...original(member), expectedRevision: 2 },
      "原因",
      "csrf",
      now,
    ),
  );
  assert.equal(fetcher.mock.callCount(), 0);
});

test("错对象、错版本、扩大范围、结果含私有字段或错误的成功状态均保留未知写入", async (t) => {
  const invalid = (error: unknown) =>
    error instanceof MemberInvitationError && error.kind === "contract" && error.outcomeUnknown;
  const m = original(member);
  const i = original(invitation);
  const cases = [
    [member, m, { ...afterMember, extra: true }, 2, m.operationId],
    [member, m, { ...afterMember, guardianId: id(44) }, 2, m.operationId],
    [member, m, { ...afterMember, verifiedAt: null }, 2, m.operationId],
    [member, m, { ...afterMember, updatedAt: "2028-01-01T00:00:00Z" }, 2, m.operationId],
    [member, m, afterMember, 3, m.operationId],
    [member, m, afterMember, 2, id(66)],
    [member, m, afterMember, 2, null],
    [member, m, afterInvitation, 2, m.operationId],
    [
      invitation,
      i,
      { ...afterInvitation, scopes: ["child.read", "progress.read"] },
      2,
      i.operationId,
    ],
    [invitation, i, { ...afterInvitation, acceptancePath: "/secret" }, 2, i.operationId],
    [invitation, i, { ...afterInvitation, effectiveStatus: "invited" }, 2, i.operationId],
  ] as const;
  const fetcher = t.mock.method(globalThis, "fetch", async () => reply(null, null));
  for (const [target, pending, data, version, op] of cases) {
    fetcher.mock.mockImplementation(async () => reply(data, version, op));
    await assert.rejects(writeRevocation(binding, target, pending, "原因", "csrf", now), invalid);
  }
  fetcher.mock.mockImplementation(
    async () =>
      new Response(reply(afterMember, 2, m.operationId).body, {
        status: 201,
        headers: { "Content-Type": "application/json" },
      }),
  );
  await assert.rejects(writeRevocation(binding, member, m, "原因", "csrf", now), invalid);
});

test("原操作区分撤回与创建、关系与邀请，并核对内外标识、版本和精确字段", async (t) => {
  for (const [target, after, path] of [
    [member, afterMember, "family-relationship-operations"],
    [invitation, afterInvitation, "family-invitation-revocation-operations"],
  ] as const) {
    const pending = original(target);
    const fetcher = t.mock.method(
      globalThis,
      "fetch",
      async (url: RequestInfo | URL, init?: RequestInit) => {
        assert.equal(
          String(url),
          `/api/v1/children/${binding.childId}/${path}/${pending.operationId}`,
        );
        assert.equal(init?.method, "GET");
        return operation(pending, after);
      },
    );
    assert.deepEqual((await readRevocationOperation(binding, pending)).data, after);
    const valid = {
      operationId: pending.operationId,
      childId: binding.childId,
      status: "completed",
      result: after,
    };
    for (const change of [
      { childId: id(89) },
      { operationId: id(90) },
      { secret: "私有证据" },
      { status: "pending" },
      { result: target },
      { result: pending.kind === "invitation" ? afterMember : afterInvitation },
    ]) {
      fetcher.mock.mockImplementation(async () =>
        reply({ ...valid, ...change }, 2, pending.operationId),
      );
      await assert.rejects(
        readRevocationOperation(binding, pending),
        (error: unknown) => error instanceof MemberInvitationError && !error.outcomeUnknown,
      );
    }
    fetcher.mock.restore();
  }
});
