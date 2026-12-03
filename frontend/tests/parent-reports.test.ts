import assert from "node:assert/strict";
import { test } from "node:test";
import "../src/grants/controller/test-loader.ts";
import {
  checkObservation,
  normalizeObservation,
  observationLength,
  prepareObservation,
  reportsPath,
  selectedWeek,
  type FamilyObservation,
} from "../src/parent-reports/contracts.ts";
import { reportReturn } from "../src/parent-reports/navigation.ts";

const { listObservations, ObservationError, readObservation, writeObservation } =
  await import("../src/parent-reports/api.ts");

const childId = "42000000-0000-4000-8000-000000000001";
const otherChild = "42000000-0000-4000-8000-000000000002";
const authorId = "42000000-0000-4000-8000-000000000003";
const observationId = "42000000-0000-4000-8000-000000000004";
const requestId = "42000000-0000-4000-8000-000000000005";
const today = "2026-12-03";
const timezone = "Asia/Shanghai";
const listingPath = `/api/v1/children/${childId}/observations`;
const detailPath = `${listingPath}/${observationId}`;
const meta = { requestId, serverTime: "2026-12-03T03:00:00Z" };
const period = { start: "2026-11-23", end: "2026-11-29", timezone };
const observation: FamilyObservation = {
  childId,
  authorId,
  observationId,
  date: "2026-11-29",
  text: "一起读绘本。",
  revision: 2,
};

test("规范化和去空白后的长度按 Unicode 码点及家庭日期判断", () => {
  const input = { date: today, text: `\u0085 e\u0301${"𠮷".repeat(1999)}\u3000` };
  assert.equal(normalizeObservation(input.text), `é${"𠮷".repeat(1999)}`);
  assert.equal(observationLength(input.text), 2000);
  assert.equal(checkObservation(input, today).text, undefined);
  assert.ok(checkObservation({ ...input, text: input.text.trim() + "𠮷" }, today).text);
  assert.ok(checkObservation({ ...input, text: "\u0085\t　" }, today).text);
  assert.ok(checkObservation({ ...input, text: "观察\0" }, today).text);
  assert.ok(checkObservation({ ...input, date: "2026-02-29" }, today).date);
  assert.ok(checkObservation({ ...input, date: "2026-12-04" }, today).date);
  assert.equal(checkObservation(input, today).date, undefined);
});

test("预填周期及来源保留同一儿童的 H03、H04 查询条件", () => {
  assert.equal(selectedWeek(`?childId=${childId}`), "current");
  assert.equal(selectedWeek(`?childId=${childId}&week=previous`), "previous");
  assert.equal(selectedWeek("?week=previous&week=current"), "current");
  assert.equal(
    reportsPath(childId, "previous"),
    `/parent/reports?childId=${childId}&week=previous`,
  );
  const origin = "https://shenban.example";
  const query = `childId=${childId}&start=2026-11-01&end=2026-11-30`;
  for (const page of ["/parent/analysis", "/parent/trends"]) {
    const source = `${origin}${page}?${query}`;
    assert.equal(reportReturn(source, origin, childId).href, `${page}?${query}`);
    assert.equal(reportReturn(source, origin, otherChild).href, `${page}?childId=${otherChild}`);
    assert.equal(
      reportReturn(`${source}&start=2026-10-10`, origin, childId).href,
      `${page}?childId=${childId}`,
    );
  }
  for (const source of [
    "",
    `${origin}/parent`,
    `https://elsewhere.example/parent/trends?${query}`,
  ]) {
    assert.equal(reportReturn(source, origin, childId).href, `/parent?childId=${childId}`);
  }
});

test("按家庭周请求稳定游标，拒绝混入其他儿童的观察", async (t) => {
  const mock = t.mock.method(globalThis, "fetch", async (path: string, init: RequestInit) => {
    assert.equal(path, `${listingPath}?week=previous&limit=20&cursor=week%2Bpage`);
    assert.equal(init?.cache, "no-store");
    return Response.json({
      data: [observation],
      meta: { ...meta, today, timezone, period, hasMore: false, nextCursor: null },
    });
  });
  const signal = new AbortController().signal;
  assert.deepEqual(await listObservations(childId, "previous", "week+page", signal), {
    records: [observation],
    today,
    period,
    nextCursor: null,
  });
  mock.mock.mockImplementationOnce(async () =>
    Response.json({
      data: [{ ...observation, childId: otherChild }],
      meta: { ...meta, today, timezone, period, hasMore: false, nextCursor: null },
    }),
  );
  await assert.rejects(listObservations(childId, "previous", null, signal), ObservationError);
});

test("创建结果未知时用原 UUID 和相同规范化载荷读取同一回执", async (t) => {
  const input = { date: today, text: " e\u0301，练习读书。　" };
  const operation = prepareObservation(input, null, null);
  const signal = new AbortController().signal;
  const saved = { ...observation, date: today, text: "é，练习读书。", revision: 1 };
  let count = 0;
  const fetch = t.mock.method(globalThis, "fetch", async (path: string, init: RequestInit) => {
    assert.equal(path, listingPath);
    assert.equal(init?.method, "POST");
    const headers = new Headers(init?.headers);
    assert.equal(headers.get("X-CSRF-Token"), "csrf-token");
    assert.equal(headers.get("Idempotency-Key"), operation.key);
    assert.deepEqual(JSON.parse(String(init?.body)), { date: today, text: saved.text });
    if (++count === 1) throw new TypeError("断开连接");
    return Response.json(
      { data: saved, meta: { ...meta, operationId: operation.key, revision: 1 } },
      { status: 201 },
    );
  });
  await assert.rejects(
    writeObservation(childId, operation, "csrf-token", signal),
    ObservationError,
  );
  const retry = prepareObservation({ ...input, text: saved.text }, null, operation);
  assert.equal(retry.key, operation.key);
  assert.deepEqual(await writeObservation(childId, retry, "csrf-token", signal), saved);
  assert.equal(fetch.mock.callCount(), 2);
});

test("版本冲突读取已移周的当前修订，确认后使用新版本和新键", async (t) => {
  const draft = { date: today, text: "保留的观察草稿。" };
  const operation = prepareObservation(draft, { observationId, expectedRevision: 1 }, null);
  const signal = new AbortController().signal;
  const fetch = t.mock.method(globalThis, "fetch", async (path: string, init: RequestInit) => {
    assert.equal(path, detailPath);
    if (!init?.method) return Response.json({ data: observation, meta: { ...meta, revision: 2 } });
    assert.equal(init.method, "PATCH");
    assert.deepEqual(JSON.parse(String(init.body)), { ...draft, expectedRevision: 1 });
    return Response.json(
      {
        error: {
          code: "REVISION_CONFLICT",
          message: "当前版本已变化",
          fieldErrors: [],
          retryable: false,
          requestId,
          currentRevision: 2,
        },
      },
      { status: 409 },
    );
  });
  await assert.rejects(
    writeObservation(childId, operation, "csrf-token", signal),
    (error: unknown) =>
      error instanceof ObservationError &&
      error.status === 409 &&
      error.code === "REVISION_CONFLICT" &&
      error.currentRevision === 2,
  );
  const latest = await readObservation(childId, observationId, signal);
  assert.deepEqual(latest, observation);
  const confirmed = prepareObservation(
    draft,
    { observationId, expectedRevision: latest.revision },
    operation,
  );
  assert.notEqual(confirmed.key, operation.key);
  const saved = { ...observation, ...draft, revision: 3 };
  fetch.mock.mockImplementationOnce(async (path: string, init: RequestInit) => {
    assert.equal(path, detailPath);
    assert.equal(new Headers(init?.headers).get("Idempotency-Key"), confirmed.key);
    assert.deepEqual(JSON.parse(String(init?.body)), { ...draft, expectedRevision: 2 });
    return Response.json({
      data: saved,
      meta: { ...meta, operationId: confirmed.key, revision: 3 },
    });
  });
  assert.deepEqual(await writeObservation(childId, confirmed, "csrf-token", signal), saved);
});
