import assert from "node:assert/strict";
import { test } from "node:test";
import "../grants/controller/test-loader.ts";
import {
  dayInZone,
  isOverview,
  periodFor,
  type Metric,
  type Overview,
  type Range,
} from "./contracts.ts";
import { metricText } from "./format.ts";
import { forgetChild, rememberChild, requestedChild, selectVisibleChild } from "./selection.ts";

const { readGuardian, readScopedOverview } = await import("./access.ts");
const { OverviewError, readRange } = await import("./api.ts");

const id = (value: number) => `00000000-0000-4000-8000-${String(value).padStart(12, "0")}`;
const childId = id(1);
const otherId = id(2);
const userId = id(3);
const requestId = id(4);
const defaultSession = id(5);
const today = "2026-12-03";
const now = "2026-12-02T16:05:00Z";
const timezone = "Asia/Shanghai";
const path = `/api/v1/children/${childId}`;

function snapshot(range: Range = 7, day = today): Overview {
  const period = periodFor(range, day, timezone);
  const metric = {
    value: null,
    sampleCount: 0,
    period,
    updatedAt: now,
    calculationVersion: null,
    numerator: null,
    denominator: null,
  };
  return {
    childId,
    period,
    today: day,
    metrics: [
      {
        ...metric,
        key: "trainingCompletionRate",
        unit: "percent",
        reason: "NO_SCHEDULE",
        denominator: 0,
        numerator: 0,
      },
      { ...metric, key: "trainingDuration", unit: "ms", reason: "NO_DURATION_DATA" },
      { ...metric, key: "pronunciationClarity", unit: "score", reason: "ASSESSMENT_UNAVAILABLE" },
      { ...metric, key: "expressionAbility", unit: "score", reason: "ASSESSMENT_UNAVAILABLE" },
    ],
    activePlan: null,
    todayTasks: [],
    recentReportId: null,
    reportStatus: "unavailable",
    updatedAt: now,
    stale: false,
  };
}

function reply(data: unknown, serverTime = now): Response {
  const meta = {
    requestId,
    serverTime,
    nextCursor: null,
    hasMore: false,
    revision: null,
    operationId: null,
  };
  return Response.json({ data, meta }, { headers: { "X-Request-ID": requestId } });
}

function sessionReply(sessionId = defaultSession, serverTime = now): Response {
  return Response.json({
    data: {
      userId,
      displayName: "测试监护人",
      status: "active",
      identityProvider: "local_research",
      identitySubject: "synthetic-guardian",
      roles: ["guardian"],
      verifiedAt: now,
      memberships: [],
      guardianChildIds: [childId],
      capabilities: [],
    },
    meta: {
      requestId,
      serverTime,
      sessionId,
      sessionExpiresAt: "2026-12-06T00:00:00Z",
      csrfToken: "csrf",
    },
  });
}

function metric(data: Overview, key: Metric["key"]): Metric {
  const found = data.metrics.find((item) => item.key === key);
  assert(found);
  return found;
}

test("空值和真实零分开展示，训练毫秒转换为独立用时", () => {
  const data = snapshot();
  assert(isOverview(data));
  const rate = metric(data, "trainingCompletionRate");
  const duration = metric(data, "trainingDuration");
  assert.equal(metricText(rate), "暂无安排");
  assert.equal(metricText({ ...rate, denominator: 2, reason: null, value: 0 }), "0%");
  assert.equal(metricText(duration), "暂无数据");
  assert.equal(metricText({ ...duration, value: 0, reason: null }), "0 秒");
  assert.equal(metricText({ ...duration, value: 65_000, reason: null }), "1 分 5 秒");
  assert.equal(metricText(metric(data, "pronunciationClarity")), "暂无评估");
});

test("报告状态与精确版本标识必须成对有效", () => {
  const data = snapshot();
  const version = id(9);
  assert(isOverview(data));
  assert(isOverview({ ...data, reportStatus: "available", recentReportId: version }));
  assert(!isOverview({ ...data, recentReportId: version }));
  assert(!isOverview({ ...data, reportStatus: "available" }));
  assert(!isOverview({ ...data, reportStatus: "available", recentReportId: "invalid" }));
  assert(!isOverview({ ...data, reportStatus: "signed", recentReportId: version }));
});

test("仅在无显式儿童链接时恢复同一已核对会话中的可见儿童", (t) => {
  const entries = new Map<string, string>();
  const original = Object.getOwnPropertyDescriptor(globalThis, "sessionStorage");
  Object.defineProperty(globalThis, "sessionStorage", {
    configurable: true,
    value: {
      getItem: (key: string) => entries.get(key) ?? null,
      setItem: (key: string, value: string) => entries.set(key, value),
      removeItem: (key: string) => entries.delete(key),
    },
  });
  t.after(() => {
    if (original) Object.defineProperty(globalThis, "sessionStorage", original);
    else Reflect.deleteProperty(globalThis, "sessionStorage");
  });
  const first = { childId, nickname: "甲" };
  const last = { childId: otherId, nickname: "乙" };
  const children = [first, last];
  rememberChild(defaultSession, last.childId);
  assert.deepEqual([...entries.values()], [`${defaultSession}/${last.childId}`]);

  assert.equal(selectVisibleChild(children, requestedChild(""), defaultSession), last);
  assert.equal(
    selectVisibleChild(children, requestedChild(`?childId=${first.childId}`), defaultSession),
    first,
  );
  assert.equal(
    selectVisibleChild([first], requestedChild(`?childId=${last.childId}`), defaultSession),
    undefined,
  );
  assert.equal(
    selectVisibleChild(children, requestedChild("?childId=invalid"), defaultSession),
    undefined,
  );
  assert.equal(
    selectVisibleChild(
      children,
      requestedChild(`?childId=${childId}&childId=${otherId}`),
      defaultSession,
    ),
    undefined,
  );
  assert.equal(selectVisibleChild([first], requestedChild(""), defaultSession), first);
  assert.equal(selectVisibleChild(children, requestedChild(""), id(8)), first);

  forgetChild(defaultSession, first.childId);
  assert.equal(selectVisibleChild(children, null, defaultSession), last);
  forgetChild(defaultSession, last.childId);
  assert.equal(entries.size, 0);
  assert.equal(selectVisibleChild(children, null, defaultSession), first);
});

test("无日期读取默认七天，显式周期使用服务端家庭日期，跨日重读", async (t) => {
  assert.equal(dayInZone(Date.parse(now), timezone), "2026-12-03");
  assert.equal(dayInZone(Date.parse(now), "America/Los_Angeles"), "2026-12-02");
  const seen: string[] = [];
  t.mock.method(globalThis, "fetch", async (input: string, init: RequestInit) => {
    seen.push(input);
    assert.equal(init.credentials, "same-origin");
    assert.equal(init.cache, "no-store");
    if (input === `${path}/overview`) return reply(snapshot());
    const query = new URL(input, "https://local.invalid").searchParams;
    const end = query.get("end");
    const data = snapshot(30, end ?? today);
    return reply({ ...data, today: "2026-12-04" });
  });
  const signal = new AbortController().signal;
  const first = await readRange(childId, 7, undefined, signal);
  assert.deepEqual(first.period, { start: "2026-11-27", end: "2026-12-03", timezone });
  const second = await readRange(childId, 30, first, signal);
  assert.deepEqual(second.period, { start: "2026-11-05", end: "2026-12-04", timezone });
  assert.deepEqual(seen, [
    `${path}/overview`,
    `${path}/overview?start=2026-11-04&end=2026-12-03&timezone=Asia%2FShanghai`,
    `${path}/overview?start=2026-11-05&end=2026-12-04&timezone=Asia%2FShanghai`,
  ]);
});

test("拒绝儿童或周期错配，终止后丢弃仍返回的旧儿童响应", async (t) => {
  const data = { ...snapshot(), reportStatus: "available" as const, recentReportId: id(9) };
  assert(
    !isOverview({
      ...data,
      metrics: [{ ...data.metrics[0], period: snapshot(1).period }, ...data.metrics.slice(1)],
    }),
  );
  let release = () => {};
  let mismatched = true;
  t.mock.method(globalThis, "fetch", (input: string) => {
    if (input === `${path}/overview`) {
      if (mismatched) return Promise.resolve(reply({ ...data, childId: otherId }));
      return new Promise<Response>((resolve) => {
        release = () => resolve(reply(data));
      });
    }
    return Promise.resolve(reply({ ...snapshot(), childId: otherId }));
  });
  const previous = new AbortController();
  await assert.rejects(readRange(childId, 7, undefined, previous.signal), OverviewError);
  mismatched = false;
  const stale = readRange(childId, 7, undefined, previous.signal);
  previous.abort();
  const current = await readRange(otherId, 7, undefined, new AbortController().signal);
  assert.equal(current.childId, otherId);
  assert.equal(current.recentReportId, null);
  release();
  await assert.rejects(stale, { name: "AbortError" });
});

test("陈旧回退要求同一儿童、周期、登录会话和有效服务同意", async (t) => {
  const cached = { ...snapshot(), reportStatus: "available" as const, recentReportId: id(9) };
  let status = 503;
  let sessionId = defaultSession;
  let serverTime = now;
  let revokedAt: string | null = null;
  t.mock.method(globalThis, "fetch", async (input: string) => {
    if (input === "/api/v1/me") return sessionReply(sessionId, serverTime);
    if (input.startsWith(`${path}/overview`)) return new Response(null, { status });
    if (input === `${path}/grant-management-context`) {
      return reply(
        {
          childId,
          guardianId: userId,
          relationshipId: id(6),
          relationshipRevision: 1,
          relationshipRole: "primary",
          relationshipVerified: true,
          timezone,
          dataOrigin: "synthetic",
        },
        serverTime,
      );
    }
    assert(input.startsWith(`${path}/consents?`), input);
    return reply(
      [
        {
          consentId: id(7),
          childId,
          guardianId: userId,
          purpose: "service",
          policyVersion: "synthetic-test",
          evidenceRef: "synthetic-fixture",
          grantedAt: now,
          expiresAt: null,
          revokedAt,
          revision: 1,
          createdAt: now,
          updatedAt: now,
          createdBy: userId,
          dataOrigin: "synthetic",
        },
      ],
      serverTime,
    );
  });
  const signal = new AbortController().signal;
  const verified = await readGuardian(signal);
  const read = (days: Range = 7, child = childId) =>
    readScopedOverview(verified, child, days, cached, cached, signal);
  const old = await read();
  assert.equal(old.stale, true);
  assert.equal(old.data.updatedAt, cached.updatedAt);
  assert.deepEqual(old.data.metrics, cached.metrics);
  assert.equal(old.data.reportStatus, "unavailable");
  assert.equal(old.data.recentReportId, null);
  await assert.rejects(read(30), { status: 503 });
  await assert.rejects(read(7, otherId), { status: 403 });
  status = 403;
  await assert.rejects(read(), { status: 403 });
  status = 503;
  revokedAt = now;
  await assert.rejects(read(), { status: 403 });
  revokedAt = null;
  sessionId = id(8);
  await assert.rejects(read(), { status: 401 });
  sessionId = defaultSession;
  serverTime = "2026-12-03T16:01:00Z";
  await assert.rejects(read(), { status: 503 });
});
