import assert from "node:assert/strict";
import { test } from "node:test";
import { GrantError } from "../api/errors.ts";
import { readFamilyMembersPage } from "./client.ts";
import type { FamilyMember, FamilyMembersQuery } from "./contracts.ts";

const id = (value: number): string => `00000000-0000-4000-8000-${String(value).padStart(12, "0")}`;
const primary: FamilyMember = {
  relationshipId: id(1),
  childId: id(2),
  guardianId: id(3),
  displayName: "合成主监护",
  accountStatus: "active",
  role: "primary",
  relationshipStatus: "verified",
  verifiedAt: "2026-12-01T07:00:00Z",
  archivedAt: null,
  revision: 1,
  createdAt: "2026-12-01T07:00:01Z",
  updatedAt: "2026-12-01T07:00:01Z",
  createdBy: id(3),
  dataOrigin: "synthetic",
};
const co: FamilyMember = {
  ...primary,
  relationshipId: id(4),
  guardianId: id(5),
  displayName: "合成共同监护",
  role: "co_guardian",
};
const query: FamilyMembersQuery = {
  childId: primary.childId,
  primaryGuardianId: primary.guardianId,
  relationshipId: primary.relationshipId,
  relationshipRevision: primary.revision,
  dataOrigin: "synthetic",
};
const meta = {
  requestId: id(6),
  serverTime: "2026-12-01T08:00:00.000123Z",
  revision: null,
  operationId: null,
  nextCursor: null,
  hasMore: false,
};
const contract = (error: unknown): boolean =>
  error instanceof GrantError && error.kind === "contract";

function reply(data: unknown, extra: object = {}): Response {
  return Response.json(
    { data, meta: { ...meta, ...extra } },
    { headers: { "X-Request-ID": meta.requestId } },
  );
}

test("只读取明确孩子的真实关系页，并保留当前主监护绑定", async (t) => {
  t.mock.method(globalThis, "fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), "https://local.test");
    assert.equal(url.pathname, `/api/v1/children/${primary.childId}/family-members`);
    assert.equal(url.searchParams.get("includeHistory"), "false");
    assert.equal(url.searchParams.get("limit"), "2");
    assert.equal(init?.credentials, "same-origin");
    assert.equal(init?.cache, "no-store");
    return reply([primary, co]);
  });
  const result = await readFamilyMembersPage({ ...query, limit: 2 });
  assert.deepEqual(result.data, [primary, co]);
});

test("拒绝孩子、来源和当前主监护版本错配", async (t) => {
  const fetch = t.mock.method(globalThis, "fetch", async () => reply([primary]));
  const changed: FamilyMember[] = [
    { ...co, childId: id(7) },
    { ...co, dataOrigin: "real" },
    { ...primary, revision: 2 },
    { ...primary, guardianId: id(7) },
  ];
  for (const member of changed) {
    fetch.mock.mockImplementation(async () => reply([member]));
    await assert.rejects(readFamilyMembersPage(query), contract);
  }
});

test("拒绝多余的核验字段及重复关系或账号", async (t) => {
  const fetch = t.mock.method(globalThis, "fetch", async () => reply([primary]));
  for (const data of [
    [{ ...primary, verificationRef: "不应公开" }],
    [primary, primary],
    [primary, { ...co, guardianId: primary.guardianId }],
    [{ ...co, relationshipStatus: ["verified"] }],
  ]) {
    fetch.mock.mockImplementation(async () => reply(data));
    await assert.rejects(readFamilyMembersPage({ ...query, includeHistory: true }), contract);
  }
});

test("当前页拒绝未验证、已归档或未来核验关系，历史页单独读取", async (t) => {
  const pending: FamilyMember = { ...co, relationshipStatus: "pending", verifiedAt: null };
  const fetch = t.mock.method(globalThis, "fetch", async () => reply([primary]));
  for (const member of [
    pending,
    { ...co, archivedAt: co.updatedAt },
    { ...co, verifiedAt: "2027-01-01T00:00:00Z" },
  ]) {
    fetch.mock.mockImplementation(async () => reply([member]));
    await assert.rejects(readFamilyMembersPage(query), contract);
  }
  fetch.mock.mockImplementation(async () => reply([primary, pending]));
  assert.deepEqual((await readFamilyMembersPage({ ...query, includeHistory: true })).data, [
    primary,
    pending,
  ]);
  const future: FamilyMember = { ...co, verifiedAt: "2027-01-01T00:00:00Z" };
  fetch.mock.mockImplementation(async () => reply([primary, future]));
  assert.deepEqual((await readFamilyMembersPage({ ...query, includeHistory: true })).data, [
    primary,
    future,
  ]);
});

test("分页保留游标并拒绝空后续页、重复游标和超出请求数量", async (t) => {
  const cursor = "family-page-opaque-cursor";
  const fetch = t.mock.method(globalThis, "fetch", async () =>
    reply([co], { hasMore: true, nextCursor: cursor }),
  );
  const first = await readFamilyMembersPage({ ...query, limit: 1 });
  assert.equal(first.meta.nextCursor, cursor);
  await assert.rejects(readFamilyMembersPage({ ...query, limit: 1, cursor }), contract);
  fetch.mock.mockImplementation(async () => reply([], { hasMore: true, nextCursor: cursor }));
  await assert.rejects(readFamilyMembersPage(query), contract);
  fetch.mock.mockImplementation(async () => reply([primary, co]));
  await assert.rejects(readFamilyMembersPage({ ...query, limit: 1 }), contract);
});

test("输入边界失败时不发送请求", async (t) => {
  const fetch = t.mock.method(globalThis, "fetch", async () => reply([]));
  const unexpected = { ...query, role: "primary" };
  for (const value of [{ ...query, childId: "无效" }, { ...query, limit: 101 }, unexpected])
    await assert.rejects(
      readFamilyMembersPage(value),
      (error: unknown) => error instanceof GrantError && error.kind === "input",
    );
  assert.equal(fetch.mock.callCount(), 0);
});
