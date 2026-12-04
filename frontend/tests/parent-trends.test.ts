import assert from "node:assert/strict";
import { test } from "node:test";
import "../src/grants/controller/test-loader.ts";
import type { OrganizationMetrics } from "../src/collaboration/overview/contracts.ts";
import type { Metric, MetricKey, Period } from "../src/parent-overview/contracts.ts";
import type { Comparison, Trends } from "../src/parent-trends/contracts.ts";
import type { TrendQuery } from "../src/parent-trends/dates.ts";

const { onboardingReturnPath } = await import("../src/account/return.ts");
const { readMetrics } = await import("../src/collaboration/overview/api.ts");
const { OverviewChart } = await import("../src/collaboration/overview/chart.ts");
const { compareCapabilities } = await import("../src/collaboration/trends/comparison.ts");
const { downloadExport } = await import("../src/collaboration/trends/export-api.ts");
const { readGuardian } = await import("../src/parent-overview/access.ts");
const { readScopedTrends, readTrends } = await import("../src/parent-trends/api.ts");
const { chartMarks } = await import("../src/parent-trends/chart.ts");
const { metricKeys } = await import("../src/parent-trends/contracts.ts");
const { customQuery, datesFromSearch, previousPeriod, relativeQuery, validateDates } =
  await import("../src/parent-trends/dates.ts");
const { deltaText, growthText, sampleText, valueText } =
  await import("../src/parent-trends/format.ts");
const { trendsAccountPath } = await import("../src/parent-trends/view.ts");

const id = (value: number) => `10000000-0000-4000-8000-${String(value).padStart(12, "0")}`;
const childId = id(1);
const otherChild = id(2);
const requestId = id(3);
const userId = id(4);
const sessionId = id(5);
const today = "2026-12-03";
const updatedAt = "2026-12-02T16:05:00Z";
const timezone = "Asia/Shanghai";
const path = `/api/v1/children/${childId}/trends`;
const lastWeek = { start: "2026-11-27", end: today, timezone };
const orgId = id(20);
const groupId = id(21);
const orgPeriod = { start: "2026-11-06", end: today, timezone };
const clarity = {
  metric: "pronunciationClarity",
  scaleVersionId: id(23),
  scaleVersion: 1,
  scaleTitle: "发音量表",
  aggregation: "mean",
  calculationVersion: "arithmetic-mean-per-report-v1",
  summary: { value: -4, sampleCount: 4, reportCount: 2, childCount: 1 },
  points: [
    {
      start: "2026-11-09",
      end: "2026-11-15",
      value: -6,
      sampleCount: 2,
      reportCount: 1,
      childCount: 1,
      reportVersionId: null,
    },
    {
      start: "2026-11-23",
      end: "2026-11-29",
      value: -2,
      sampleCount: 2,
      reportCount: 1,
      childCount: 1,
      reportVersionId: null,
    },
  ],
} as const;

function metric(key: MetricKey, period: Period, value: number | null = null): Metric {
  const rate = key === "trainingCompletionRate";
  const duration = key === "trainingDuration";
  return {
    key,
    period,
    value,
    unit: rate ? "percent" : duration ? "ms" : "score",
    reason:
      value !== null
        ? null
        : rate
          ? "NO_SCHEDULE"
          : duration
            ? "NO_DURATION_DATA"
            : "ASSESSMENT_UNAVAILABLE",
    sampleCount: value === null ? 0 : 1,
    updatedAt,
    calculationVersion: rate ? "training-completion-v1" : duration ? "training-duration-v1" : null,
    numerator: rate ? (value ?? 0) / 100 : null,
    denominator: rate ? (value !== null ? 1 : 0) : null,
  };
}

function organizationMetrics(period = orgPeriod): OrganizationMetrics {
  return {
    orgId,
    groupId,
    granularity: "week",
    period,
    authorizedChildCount: 0,
    inTrainingChildCount: 0,
    activePlanCount: null,
    openCollaborationCount: null,
    metrics: metricKeys.map((key) => metric(key, period)),
    series: [],
  };
}

function noData(query?: TrendQuery, keys = metricKeys): Trends {
  const period = query ? { start: query.start, end: query.end, timezone } : lastWeek;
  return {
    childId,
    period,
    today,
    updatedAt,
    granularity: query?.granularity ?? "day",
    series: [],
    comparison: keys.map((key) => ({
      key,
      current: metric(key, period),
      baseline: null,
      delta: null,
      deltaUnit: null,
      growthPercent: null,
      reason: "CURRENT_UNAVAILABLE",
    })),
  };
}

function reply(data: unknown): Response {
  const meta = {
    requestId,
    serverTime: updatedAt,
    nextCursor: null,
    hasMore: false,
    revision: null,
    operationId: null,
  };
  return Response.json({ data, meta }, { headers: { "X-Request-ID": requestId } });
}

function guardianReply(session = sessionId): Response {
  return Response.json({
    data: {
      userId,
      displayName: "测试监护人",
      status: "active",
      identityProvider: "local_research",
      identitySubject: "synthetic-guardian",
      roles: ["guardian"],
      verifiedAt: updatedAt,
      memberships: [],
      guardianChildIds: [childId],
      capabilities: [],
    },
    meta: {
      requestId,
      serverTime: updatedAt,
      sessionId: session,
      sessionExpiresAt: "2026-12-06T00:00:00Z",
      csrfToken: "csrf",
    },
  });
}

const consent = {
  consentId: id(6),
  childId,
  guardianId: userId,
  purpose: "service",
  policyVersion: "synthetic-test",
  evidenceRef: "synthetic-fixture",
  grantedAt: updatedAt,
  expiresAt: null,
  revokedAt: null,
  revision: 1,
  createdAt: updatedAt,
  updatedAt,
  createdBy: userId,
  dataOrigin: "synthetic",
};

test("首页预填日期必须完整合法，错误保留可编辑的输入，账号回跳保留有效周期", () => {
  assert.deepEqual(datesFromSearch(`?childId=${childId}`), { range: { kind: "7d" } });
  const query = `?childId=${childId}&start=2024-02-29&end=2024-03-06`;
  const prefilling = datesFromSearch(query);
  assert.deepEqual(prefilling.range, { kind: "custom", start: "2024-02-29", end: "2024-03-06" });
  const next = (href: string) => onboardingReturnPath(new URL(href, "https://test.invalid").search);
  assert.equal(next(trendsAccountPath(childId, prefilling.range)), `/parent/trends${query}`);

  const invalid = datesFromSearch("?start=2024-02-29&start=2024-03-01&end=2024-02-28");
  assert.equal(invalid.range, null);
  assert.equal(invalid.issue?.field, "both");
  assert.equal(invalid.start, "2024-02-29");
  assert.equal(invalid.end, "2024-02-28");
  assert.equal(
    next(trendsAccountPath(childId, invalid.range)),
    `/parent/trends?childId=${childId}`,
  );
  assert.equal(next(trendsAccountPath(null, invalid.range)), "/parent/trends");
  assert.equal(datesFromSearch("?start=2024-02-29").issue?.field, "end");
  assert.equal(validateDates("2026-02-29", "2026-03-01")?.field, "start");
  assert.equal(validateDates("2026-12-04", today)?.field, "end");
});

test("自然日窗口使用家庭日期，月末和夏令时附近仍用相邻等长周期", () => {
  assert.deepEqual(relativeQuery("30d", today, timezone), {
    start: "2026-11-04",
    end: today,
    granularity: "week",
  });
  assert.deepEqual(relativeQuery("3m", "2024-05-31", timezone), {
    start: "2024-03-01",
    end: "2024-05-31",
    granularity: "month",
  });
  assert.deepEqual(
    previousPeriod({
      start: "2026-03-07",
      end: "2026-03-10",
      timezone: "America/New_York",
    }),
    { start: "2026-03-03", end: "2026-03-06", timezone: "America/New_York" },
  );
});

test("零值可选、空桶和不连续日期断线，百分点与增长率各自展示", () => {
  const rate = "trainingCompletionRate";
  const points = [0, null, 100, 100, 100].map((value, index) => {
    const day = ["2026-11-27", "2026-11-28", "2026-11-29", "2026-11-30", today][index]!;
    return metric(rate, { start: day, end: day, timezone }, value);
  });
  const marks = chartMarks(points, 100);
  assert.deepEqual(
    marks.map(({ metric: item }) => item.value),
    [0, 100, 100, 100],
  );
  assert.deepEqual(
    marks.map(({ startsSegment }) => startsSegment),
    [true, true, false, true],
  );
  assert(marks[1]!.x - marks[0]!.x > marks[2]!.x - marks[1]!.x);
  assert.match(sampleText(marks[0]!.metric), /样本量 1.+training-completion-v1/);
  assert.equal(valueText(marks[0]!.metric), "0%");
  assert.equal(valueText(metric(rate, lastWeek)), "暂无安排");
  assert.equal(valueText(metric("expressionAbility", lastWeek)), "不足以评估");

  const baseline = previousPeriod(lastWeek);
  assert(baseline);
  const item: Comparison = {
    key: rate,
    current: metric(rate, lastWeek, 100),
    baseline: metric(rate, baseline, 0),
    delta: 100,
    deltaUnit: "percentage_points",
    growthPercent: null,
    reason: "BASELINE_ZERO",
  };
  assert.equal(deltaText(item), "+100 个百分点");
  assert.equal(growthText(item), "上期为 0，无法计算增长率");
  assert.equal(
    growthText({
      ...item,
      baseline: metric(rate, baseline, 100),
      growthPercent: 0,
      delta: 0,
      reason: null,
    }),
    "增长率 0%",
  );
});

test("默认真实请求不带查询字段，自定义用重复键并允许整段空数据", async (t) => {
  const range = { kind: "custom", start: "2026-11-01", end: "2026-11-30" } as const;
  const query = customQuery(range);
  const keys: MetricKey[] = ["trainingCompletionRate", "trainingDuration"];
  const fetcher = t.mock.method(globalThis, "fetch", async (input: string, init: RequestInit) => {
    assert.equal(init.mode, "same-origin");
    assert.equal(init.credentials, "same-origin");
    assert.equal(init.cache, "no-store");
    assert.equal(new Headers(init.headers).has("X-Organization-ID"), false);
    if (input === path) return reply(noData());
    assert.equal(
      input,
      `${path}?start=2026-11-01&end=2026-11-30&granularity=week` +
        "&metricKeys=trainingCompletionRate&metricKeys=trainingDuration",
    );
    return reply(noData(query, keys));
  });
  const signal = new AbortController().signal;
  assert.deepEqual((await readTrends(childId, signal)).series, []);
  assert.equal((await readTrends(childId, signal, query, keys)).granularity, "week");
  await readTrends(childId, signal, query, keys);
  assert.equal(fetcher.mock.callCount(), 3);
  fetcher.mock.mockImplementationOnce(async () =>
    reply({ ...noData(query, keys), reportVersionId: id(9) }),
  );
  await assert.rejects(readTrends(childId, signal, query, keys), { status: 0 });
});

test("机构报告趋势核对确切儿童、报告版本、请求日期和报告时区", async (t) => {
  const keys: MetricKey[] = ["pronunciationClarity", "expressionAbility"];
  const query = { start: "2026-11-04", end: today, granularity: "week" } as const;
  const scope = { orgId: id(8), reportVersionId: id(9), timezone };
  const expected = { ...noData(query, keys), reportVersionId: scope.reportVersionId };
  let data: Trends = expected;
  t.mock.method(globalThis, "fetch", async (input: string, init: RequestInit) => {
    const url = new URL(input, "https://test.invalid");
    assert.equal(url.pathname, path);
    assert.equal(new Headers(init.headers).get("X-Organization-ID"), scope.orgId);
    assert.deepEqual(url.searchParams.getAll("reportVersionId"), [scope.reportVersionId]);
    assert.equal(url.searchParams.get("start"), "2026-11-04");
    assert.equal(url.searchParams.get("end"), today);
    assert.equal(url.searchParams.get("granularity"), "week");
    assert.deepEqual(url.searchParams.getAll("metricKeys"), keys);
    return reply(data);
  });

  const read = () => readTrends(childId, new AbortController().signal, query, keys, scope);
  assert.deepEqual(await read(), expected);
  for (const wrong of [
    noData(query, keys),
    { ...expected, reportVersionId: id(10) },
    { ...expected, childId: otherChild },
    { ...expected, ...noData({ ...query, start: "2026-11-03" }, keys) },
  ]) {
    data = wrong;
    await assert.rejects(read(), { status: 0 });
  }
  const wrongZone = { ...expected.period, timezone: "America/New_York" };
  data = {
    ...expected,
    period: wrongZone,
    comparison: expected.comparison.map((item) => ({
      ...item,
      current: { ...item.current, period: wrongZone },
    })),
  };
  await assert.rejects(read(), { status: 0 });
});

test("同桶的真实训练指标同时保留，其他指标缺失时不补测量值", async (t) => {
  const query = { start: "2026-12-03", end: "2026-12-03", granularity: "day" } as const;
  const empty = noData(query);
  const rate = metric("trainingCompletionRate", empty.period, 0);
  const duration = metric("trainingDuration", empty.period, 1250);
  const series = [rate, duration];
  const data = {
    ...empty,
    series,
    comparison: empty.comparison.map((item) => {
      const current = series.find(({ key }) => item.key === key);
      return current ? { ...item, current, reason: "BASELINE_UNAVAILABLE" } : item;
    }),
  };
  t.mock.method(globalThis, "fetch", async () => reply(data));
  const result = await readTrends(childId, new AbortController().signal, query);
  assert.deepEqual(result.series, series);
  assert.equal(
    result.comparison.find(({ key }) => key === "pronunciationClarity")?.current.value,
    null,
  );
});

test("自定义查询重验会话和必要服务同意，禁止跨儿童或不匹配周期的回执", async (t) => {
  const range = { kind: "custom", start: "2026-11-01", end: "2026-11-30" } as const;
  const expected = noData(customQuery(range));
  const signal = new AbortController().signal;
  let data = expected;
  let allow = true;
  let latestSession = sessionId;
  const calls: string[] = [];
  t.mock.method(globalThis, "fetch", async (input: string) => {
    calls.push(input);
    if (input === "/api/v1/me") return guardianReply(latestSession);
    if (input.includes("/consents?")) return reply(allow ? [consent] : []);
    assert(input.startsWith(`${path}?`));
    return reply(data);
  });
  const scope = await readGuardian(signal);
  const read = () => readScopedTrends(scope, childId, range, signal);
  assert.deepEqual((await read()).data, expected);
  assert.deepEqual(
    calls.map((url) => url.split("?")[0]),
    ["/api/v1/me", path, `/api/v1/children/${childId}/consents`, "/api/v1/me"],
  );
  await assert.rejects(readScopedTrends(scope, otherChild, range, signal), { status: 403 });
  assert.equal(calls.length, 4);
  allow = false;
  await assert.rejects(read(), { status: 403 });
  allow = true;
  latestSession = id(7);
  await assert.rejects(read(), { status: 401 });
  data = { ...expected, childId: otherChild };
  await assert.rejects(read(), { status: 0 });
  data = noData({ start: "2026-11-02", end: "2026-11-30", granularity: "week" });
  await assert.rejects(read(), { status: 0 });
});

test("查询预设时跨过家庭午夜会重算日期，增长趋势仍绑定最后一次查询", async (t) => {
  const nextDay = "2026-12-04";
  const previous = { start: "2026-09-04", end: today, granularity: "month" } as const;
  const next = { start: "2026-09-05", end: nextDay, granularity: "month" } as const;
  const signals: string[] = [];
  t.mock.method(globalThis, "fetch", async (input: string) => {
    if (input === "/api/v1/me") return guardianReply();
    if (input.includes("/consents?")) return reply([consent]);
    signals.push(input);
    if (input === path) return reply(noData());
    if (input === `${path}?${new URLSearchParams(previous)}`) {
      return reply({ ...noData(previous), today: nextDay });
    }
    assert.equal(input, `${path}?${new URLSearchParams(next)}`);
    return reply({ ...noData(next), today: nextDay });
  });
  const signal = new AbortController().signal;
  const scope = await readGuardian(signal);
  const { data } = await readScopedTrends(scope, childId, { kind: "3m" }, signal);
  assert.deepEqual(data.period, { start: next.start, end: next.end, timezone });
  assert.equal(signals.length, 3);
});

test("旧儿童请求取消后即使返回成功也不交付数据", async (t) => {
  let release: (response: Response) => void = () => {};
  const late = new Promise<Response>((resolve) => {
    release = resolve;
  });
  t.mock.method(globalThis, "fetch", async (input: string) => {
    if (input === path) return late;
    assert.equal(input, `/api/v1/children/${otherChild}/trends`);
    return reply({ ...noData(), childId: otherChild });
  });
  const previous = new AbortController();
  const discarded = assert.rejects(readTrends(childId, previous.signal), { name: "AbortError" });
  previous.abort();
  const data = await readTrends(otherChild, new AbortController().signal);
  release(reply(noData()));
  await discarded;
  assert.equal(data.childId, otherChild);
});

test("班组能力统计接受负分和稀疏周点，并核对班组、个人范围和合法分桶", async (t) => {
  const legacy = organizationMetrics();
  const answer = { ...legacy, capabilitySeries: [clarity] };
  let data: unknown = answer;
  t.mock.method(globalThis, "fetch", async (input: string, init: RequestInit) => {
    const url = new URL(input, "https://test.invalid");
    assert.equal(url.pathname, `/api/v1/organizations/${orgId}/metrics`);
    assert.equal(url.searchParams.get("groupId"), groupId);
    assert.equal(url.searchParams.get("granularity"), "week");
    assert.equal(new Headers(init.headers).get("X-Organization-ID"), orgId);
    return reply(data);
  });
  const read = () => readMetrics(orgId, groupId, orgPeriod, new AbortController().signal);
  assert.deepEqual(await read(), answer);
  data = legacy;
  assert.deepEqual(await read(), legacy);
  for (const invalid of [
    { ...answer, groupId: id(22) },
    { ...answer, childId },
    { ...answer, capabilitySeries: [clarity, clarity] },
    ...[
      { ...clarity, scaleVersion: 0 },
      { ...clarity, calculationVersion: undefined },
      { ...clarity, calculationVersion: "arithmetic-mean-per-report-v2" },
      { ...clarity, summary: { ...clarity.summary, reportCount: 0 } },
      { ...clarity, summary: { ...clarity.summary, reportCount: 5 } },
      { ...clarity, points: [{ ...clarity.points[0], childCount: 2 }] },
      { ...clarity, points: [] },
      { ...clarity, points: [...clarity.points].reverse() },
      { ...clarity, points: [{ ...clarity.points[0], start: "2026-11-05" }] },
      { ...clarity, points: [{ ...clarity.points[0], reportVersionId: id(24) }] },
    ].map((entry) => ({ ...answer, capabilitySeries: [entry] })),
  ]) {
    data = invalid;
    await assert.rejects(read(), { status: 0 });
  }
});

test("能力图沿用答复粒度和桶数，切组清除点详情及旧能力选项", (t) => {
  class ChartNode extends EventTarget {
    readonly attributes = new Map<string, string>();
    readonly children: ChartNode[] = [];
    readonly dataset: { metric?: string } = {};
    readonly style: { minWidth?: string } = {};
    className = "";
    textContent = "";

    setAttribute(key: string, value: string): void {
      this.attributes.set(key, value);
    }
    append(...nodes: ChartNode[]): void {
      this.children.push(...nodes);
    }
    prepend(...nodes: ChartNode[]): void {
      this.children.unshift(...nodes);
    }
    replaceChildren(...nodes: ChartNode[]): void {
      this.children.splice(0, this.children.length, ...nodes);
    }
    getBoundingClientRect() {
      return { width: 0, height: 0 };
    }
  }
  const browser = {
    document: { createElement: () => new ChartNode() },
    ResizeObserver: class {
      observe(): void {}
      disconnect(): void {}
    },
  };
  for (const [key, value] of Object.entries(browser)) {
    const original = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, { value, configurable: true });
    t.after(() => {
      if (original) Object.defineProperty(globalThis, key, original);
      else Reflect.deleteProperty(globalThis, key);
    });
  }
  const nodes = (node: ChartNode): ChartNode[] => [node, ...node.children.flatMap(nodes)];
  const host = new ChartNode();
  const chart = new OverviewChart(host as unknown as HTMLElement);
  const period = { start: "2026-12-01", end: today, timezone };
  const days = ["2026-12-01", "2026-12-02", today];
  const daily = { ...organizationMetrics(period), granularity: "day" } as const;
  chart.show({
    ...daily,
    series: days.map((day) => organizationMetrics({ start: day, end: day, timezone })),
    capabilitySeries: [
      {
        ...clarity,
        points: [
          { ...clarity.points[0], start: period.start, end: period.start },
          { ...clarity.points[1], start: today, end: today },
        ],
      },
    ],
  });
  assert(nodes(host).some((node) => node.textContent === "按日 · 单位 分"));
  assert.equal(
    nodes(host).find((node) => node.className === "collaboration-chart-frame")?.style.minWidth,
    "144px",
  );
  const points = nodes(host).filter((node) => node.className === "collaboration-point");
  assert.equal(points.length, 2);
  points[0]?.dispatchEvent(new Event("click"));
  assert.equal(points[0]?.attributes.get("aria-pressed"), "true");
  assert(nodes(host).some((node) => node.textContent === "2026-12-01 · -6 分"));
  assert(
    nodes(host).some((node) => node.textContent === "有效评分题 2 道 · 签发报告 1 份 · 儿童 1 人"),
  );

  chart.clear();
  assert.deepEqual(host.children, []);
  chart.show({ ...daily, groupId: id(22) });
  assert(nodes(host).some((node) => node.textContent.includes("暂无可用的签发报告能力数据")));
  assert.equal(
    nodes(host).some((node) => node.className === "collaboration-point"),
    false,
  );
});

test("班组等长对比按分项、量表版本和计分方式配对，保留负分和零基期分差", () => {
  const word = { ...clarity, metric: "wordExpression", aggregation: "sum" } as const;
  const sentence = { ...clarity, metric: "sentenceExpression" } as const;
  const priorClarity = { ...clarity, summary: { ...clarity.summary, value: -8 } };
  const priorWord = { ...word, summary: { ...word.summary, value: 0 } };
  const priorSentence = { ...sentence, summary: { ...sentence.summary, value: 2 } };
  const otherScale = { ...clarity, scaleVersionId: id(25), scaleVersion: 2 };
  const otherMethod = { ...sentence, aggregation: "sum" } as const;
  const comparisons = compareCapabilities(
    [clarity, word, sentence, otherMethod],
    [priorWord, otherScale, priorClarity, priorSentence],
    true,
  );
  assert.deepEqual(
    comparisons.map(({ current, previous, change }) => [
      current?.metric ?? null,
      previous?.metric ?? null,
      change,
    ]),
    [
      ["pronunciationClarity", "pronunciationClarity", "+4 分 · 上期分数为负，未计算增长率"],
      ["wordExpression", "wordExpression", "−4 分 · 上期为 0，无法计算增长率"],
      ["sentenceExpression", "sentenceExpression", "−6 分 · 增长率 −300%"],
      ["sentenceExpression", null, "上期缺少同口径数据"],
      [null, "pronunciationClarity", "本期缺少同口径数据"],
    ],
  );
  assert.equal(
    compareCapabilities([clarity], [priorClarity], false)[0]?.change,
    "本期尚未结束，暂不比较。",
  );
});

test("群组汇总下载核对本期和上期的能力摘要与数据点，并兼容旧文件", async (t) => {
  const period = previousPeriod(orgPeriod);
  assert(period);
  const priorClarity = {
    ...clarity,
    points: [{ ...clarity.points[0], start: "2026-10-12", end: "2026-10-18" }],
  };
  const current = { ...organizationMetrics(), capabilitySeries: [clarity] };
  const previous = { ...organizationMetrics(period), capabilitySeries: [priorClarity] };
  const scope = { current, previous };
  const exportId = id(26);
  const receipt = { exportId, status: "completed", deadline: performance.now() + 30_000 } as const;
  const payload = {
    version: 1,
    generatedAt: updatedAt,
    filterSnapshot: {
      orgId,
      groupId,
      start: orgPeriod.start,
      end: orgPeriod.end,
      granularity: "week",
      comparisonStart: period.start,
      comparisonEnd: period.end,
    },
    current,
    comparison: previous,
  };
  let answer: unknown = payload;
  t.mock.method(globalThis, "fetch", async (input: string, init: RequestInit) => {
    assert.equal(input, `/api/v1/exports/${exportId}/download?orgId=${orgId}`);
    assert.equal(init.cache, "no-store");
    return Response.json(answer, { headers: { "Content-Disposition": "attachment" } });
  });
  const signal = new AbortController().signal;
  assert.deepEqual(
    JSON.parse(await (await downloadExport(receipt, scope, signal)).text()),
    payload,
  );

  for (const changed of [
    { ...payload, current: organizationMetrics() },
    {
      ...payload,
      current: {
        ...current,
        capabilitySeries: [{ ...clarity, summary: { ...clarity.summary, value: -3.999 } }],
      },
    },
    {
      ...payload,
      comparison: {
        ...previous,
        capabilitySeries: [
          { ...priorClarity, points: [{ ...priorClarity.points[0]!, sampleCount: 3 }] },
        ],
      },
    },
  ]) {
    answer = changed;
    await assert.rejects(downloadExport(receipt, scope, signal), { status: 409 });
  }
  answer = {
    ...payload,
    current: {
      ...current,
      capabilitySeries: [{ ...clarity, calculationVersion: "arithmetic-mean-per-report-v2" }],
    },
  };
  await assert.rejects(downloadExport(receipt, scope, signal), { status: 0 });

  const legacy = { current: organizationMetrics(), previous: organizationMetrics(period) };
  answer = { ...payload, current: legacy.current, comparison: legacy.previous };
  assert.deepEqual(
    JSON.parse(await (await downloadExport(receipt, legacy, signal)).text()),
    answer,
  );
});
