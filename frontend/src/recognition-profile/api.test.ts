import assert from "node:assert/strict";
import { test } from "node:test";
import { readProfile, writeProfile } from "./api.ts";

const id = (suffix: string) => `00000000-0000-4000-8000-00000000000${suffix}`;
const childId = id("1");
const verifiedAt = "2026-12-02T12:00:00Z";
const candidate = {
  profileId: id("2"),
  childId,
  version: 2,
  modelVersionId: "synthetic-profile",
  status: "ready",
  active: false,
  revision: 4,
  sourceSampleIds: [id("3")],
  consentId: id("4"),
  verifiedAt,
  activeVersion: 1,
  canEnable: true,
  unavailableReason: null,
} as const;

function reply(data: object | null, revision: number | null, key = "") {
  const meta = {
    requestId: id("5"),
    serverTime: verifiedAt,
    revision,
    nextCursor: null,
    hasMore: false,
    operationId: key || null,
  };
  return Response.json({ data, meta }, { headers: { "X-Request-ID": meta.requestId } });
}

test("读取档案保留较早的启用版本，且无候选时返回空值", async (t) => {
  const responses = [reply(candidate, 4), reply(null, null)];
  t.mock.method(globalThis, "fetch", async () => responses.shift());
  const signal = new AbortController().signal;
  assert.deepEqual(await readProfile(childId, signal), candidate);
  assert.equal(await readProfile(childId, signal), null);
});

test("拒绝其他儿童的候选以及互相矛盾的启用状态", async (t) => {
  const responses = [
    reply({ ...candidate, childId: id("9") }, 4),
    reply({ ...candidate, active: true }, 4),
  ];
  t.mock.method(globalThis, "fetch", async () => responses.shift());
  const signal = new AbortController().signal;
  await assert.rejects(readProfile(childId, signal));
  await assert.rejects(readProfile(childId, signal));
});

test("按原修订和幂等键提交，接纳服务器返回的最新档案", async (t) => {
  const key = id("6");
  const latest = { ...candidate, activeVersion: null, revision: 5 };
  const fetch = t.mock.method(globalThis, "fetch", async (path: string, request: RequestInit) => {
    assert.equal(path, `/api/v1/children/${childId}/recognition-profile`);
    assert.equal(request.method, "PATCH");
    const headers = new Headers(request.headers);
    assert.equal(headers.get("Idempotency-Key"), key);
    assert.match(headers.get("X-CSRF-Token") ?? "", /^synthetic-csrf-[12]$/);
    assert.equal(request.body, '{"active":false,"expectedRevision":4}');
    return reply(latest, 5, key);
  });
  const signal = new AbortController().signal;
  const operation = { key, active: false, expectedRevision: 4 };
  assert.deepEqual(await writeProfile(childId, operation, "synthetic-csrf-1", signal), latest);
  assert.deepEqual(await writeProfile(childId, operation, "synthetic-csrf-2", signal), latest);
  assert.equal(fetch.mock.callCount(), 2);
});
