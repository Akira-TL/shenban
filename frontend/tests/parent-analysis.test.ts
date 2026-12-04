import assert from "node:assert/strict";
import { test } from "node:test";
import type { Consent } from "../src/consents/contracts.ts";
import "../src/grants/controller/test-loader.ts";
import type { AudioClip } from "../src/parent-analysis/api.ts";
import {
  prefilledDates,
  type Analysis,
  type AnalysisExample,
  type AnalysisVersion,
} from "../src/parent-analysis/contracts.ts";
import type { Period } from "../src/parent-overview/contracts.ts";
import type { AssessmentSource, TrendMetric, Trends } from "../src/parent-trends/contracts.ts";

const { readGuardian } = await import("../src/parent-overview/access.ts");
const { AnalysisError, readAnalysis, readAnalysisTrends, readAudio } =
  await import("../src/parent-analysis/api.ts");
const { AnalysisAudio } = await import("../src/parent-analysis/audio.ts");
const { TrendsError } = await import("../src/parent-trends/api.ts");

const childId = "38000000-0000-4000-8000-000000000001";
const otherChild = "38000000-0000-4000-8000-000000000002";
const requestId = "38000000-0000-4000-8000-000000000003";
const contentVersionId = "38000000-0000-4000-8000-000000000004";
const recordingId = "38000000-0000-4000-8000-000000000005";
const itemId = "38000000-0000-4000-8000-000000000006";
const attemptId = "38000000-0000-4000-8000-000000000007";
const assetId = "38000000-0000-4000-8000-000000000008";
const original: AudioClip = {
  kind: "original",
  path: `/api/v1/recordings/${recordingId}/media?purpose=service`,
};
const reference: AudioClip = {
  kind: "reference",
  contentVersionId,
  path: `/api/v1/contents/${contentVersionId}/assets/${assetId}`,
};
const defaultPeriod = { start: "2026-11-27", end: "2026-12-03", timezone: "Asia/Shanghai" };
const singleDay = { start: "2026-12-03", end: "2026-12-03" };
const updatedAt = "2026-12-02T18:30:00Z";
const guardianSessionId = "38000000-0000-4000-8000-000000000020";
const guardianId = "38000000-0000-4000-8000-000000000021";
const trendKeys = ["pronunciationClarity", "expressionAbility"] as const;
const serviceConsent: Consent = {
  consentId: "38000000-0000-4000-8000-000000000022",
  childId,
  guardianId,
  purpose: "service",
  policyVersion: "synthetic-test",
  evidenceRef: "synthetic-fixture",
  grantedAt: updatedAt,
  expiresAt: null,
  revokedAt: null,
  revision: 1,
  createdAt: updatedAt,
  updatedAt,
  createdBy: guardianId,
  dataOrigin: "synthetic",
};
const example: AnalysisExample = {
  attemptId,
  itemId,
  contentVersionId,
  itemLabel: "练习音节",
  submittedAt: "2026-12-02T16:00:00Z",
  originalAudioUrl: original.path,
  referenceAudioUrl: reference.path,
  status: "unscored",
};
const selected: AnalysisVersion = {
  analysisVersion: "38000000-0000-4000-8000-000000000009",
  calculationVersion: "arithmetic_mean_per_recording",
  modelLabel: "测试模型",
  algorithmVersion: "38000000-0000-4000-8000-000000000010",
  policyVersionId: "38000000-0000-4000-8000-000000000011",
  validationReportId: "38000000-0000-4000-8000-000000000012",
  professionalApprovalId: "38000000-0000-4000-8000-000000000013",
  analysisApprovalId: "38000000-0000-4000-8000-000000000014",
  sampleCount: 3,
  latestEvaluatedAt: updatedAt,
};
const selectedAnalysis = {
  analysisVersion: selected.analysisVersion,
  algorithmVersion: selected.algorithmVersion,
  sampleCount: selected.sampleCount,
  versions: [selected],
  score: {
    value: 3,
    scaleLabel: "测试量表",
    scaleMin: 0,
    scaleMax: 5,
    minimumSamples: 1,
    reason: null,
  },
  reason: null,
} satisfies Partial<Analysis>;

function reply(overrides: Partial<Analysis> = {}): Response {
  const data: Analysis = {
    childId,
    today: "2026-12-03",
    period: defaultPeriod,
    updatedAt,
    phonemes: [],
    errors: [],
    errorReason: "ERROR_TYPES_UNAVAILABLE",
    sampleCount: 0,
    confidence: null,
    algorithmVersion: null,
    analysisVersion: null,
    versions: [],
    score: null,
    reason: "ASSESSMENT_UNAVAILABLE",
    examples: [example],
    ...overrides,
  };
  return Response.json(
    { data, meta: { requestId, serverTime: updatedAt } },
    { headers: { "X-Request-ID": requestId } },
  );
}

function guardianReply(sessionId = guardianSessionId, serverTime = updatedAt): Response {
  return Response.json({
    data: {
      userId: guardianId,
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
      serverTime,
      sessionId,
      sessionExpiresAt: "2026-12-06T00:00:00Z",
      csrfToken: "csrf",
    },
  });
}

function consentReply(data: readonly Consent[] = [serviceConsent]): Response {
  return Response.json({
    data,
    meta: { requestId, serverTime: updatedAt, nextCursor: null, hasMore: false },
  });
}

function trendReply(
  period: Period,
  series: readonly TrendMetric[] = [],
  returnedChildId = childId,
): Response {
  const current = [...series];
  for (const key of trendKeys) {
    if (current.some((point) => point.key === key)) continue;
    current.push({
      key,
      period,
      value: null,
      unit: "score",
      sampleCount: 0,
      reason: "ASSESSMENT_UNAVAILABLE",
      updatedAt,
      calculationVersion: null,
      numerator: null,
      denominator: null,
    });
  }
  const data: Trends = {
    childId: returnedChildId,
    period,
    today: defaultPeriod.end,
    granularity: "day",
    updatedAt,
    series,
    comparison: current.map((point) => ({
      key: point.key,
      current: point,
      baseline: null,
      delta: null,
      deltaUnit: null,
      growthPercent: null,
      reason: point.value === null ? "CURRENT_UNAVAILABLE" : "BASELINE_UNAVAILABLE",
    })),
  };
  return Response.json(
    { data, meta: { requestId, serverTime: updatedAt } },
    { headers: { "X-Request-ID": requestId } },
  );
}

function assessmentPoint(period: Period, source: AssessmentSource, value: number): TrendMetric {
  const { metric, scaleVersionId, method } = source;
  return {
    key: metric === "pronunciationClarity" ? "pronunciationClarity" : "expressionAbility",
    assessmentSource: source,
    period,
    value,
    unit: "score",
    sampleCount: 2,
    reportCount: 1,
    reason: null,
    updatedAt,
    calculationVersion: `assessment-capability-v1/${scaleVersionId}/${method}/${metric}`,
    numerator: null,
    denominator: null,
  };
}

test("预填周期接受真实日历日期，缺项、重复或倒序时不退回默认周期", () => {
  assert.equal(prefilledDates(new URLSearchParams({ childId })), null);
  assert.deepEqual(prefilledDates(new URLSearchParams({ childId, ...singleDay })), singleDay);
  for (const query of [
    "start=2026-12-03",
    "start=2026-12-03&end=2026-12-03&end=2026-12-03",
    "start=2026-02-29&end=2026-03-01",
    "start=2026-12-04&end=2026-12-03",
  ]) {
    assert.equal(prefilledDates(new URLSearchParams(query)), undefined);
  }
});

test("默认读取家庭近七天，预填查询只接受同儿童和同日期的回执", async (t) => {
  const customPeriod = { ...defaultPeriod, ...singleDay };
  const responses = [
    reply(),
    reply({ period: customPeriod }),
    reply({ childId: otherChild, period: customPeriod }),
    reply(),
  ];
  const fetch = t.mock.method(globalThis, "fetch", async () => {
    const response = responses.shift();
    assert.ok(response);
    return response;
  });
  const { signal } = new AbortController();
  const path = `/api/v1/children/${childId}/analysis`;
  assert.deepEqual((await readAnalysis(childId, null, signal)).period, defaultPeriod);
  const current = await readAnalysis(childId, singleDay, signal);
  assert.deepEqual(current.period, customPeriod);
  assert.deepEqual(current.examples, [example]);
  assert.equal(fetch.mock.calls[0]?.arguments[0], path);
  assert.equal(fetch.mock.calls[1]?.arguments[0], `${path}?start=2026-12-03&end=2026-12-03`);
  await assert.rejects(readAnalysis(childId, singleDay, signal), AnalysisError);
  await assert.rejects(readAnalysis(childId, singleDay, signal), AnalysisError);
});

test("能力趋势仅查询音节分析已确认的周期和指标，空回执与错配回执分别处理", async (t) => {
  const period = { ...defaultPeriod, ...singleDay };
  let returnedPeriod = period;
  let returnedChildId = childId;
  let consentReads = 0;
  const childPath = `/api/v1/children/${childId}`;
  t.mock.method(globalThis, "fetch", async (path: string, init?: RequestInit) => {
    if (path === "/api/v1/me") return guardianReply();
    if (path === `${childPath}/analysis?start=${period.start}&end=${period.end}`)
      return reply({ period, examples: [] });
    if (path === `${childPath}/consents?includeHistory=false&limit=20`) {
      consentReads += 1;
      return consentReply();
    }
    const [endpoint, search] = path.split("?");
    assert.equal(endpoint, `${childPath}/trends`);
    assert.deepEqual(
      [...new URLSearchParams(search)],
      [
        ["start", period.start],
        ["end", period.end],
        ["granularity", "day"],
        ["metricKeys", "pronunciationClarity"],
        ["metricKeys", "expressionAbility"],
      ],
    );
    assert.equal(init?.credentials, "same-origin");
    assert.equal(new Headers(init?.headers).has("X-Organization-ID"), false);
    return trendReply(returnedPeriod, [], returnedChildId);
  });
  const { signal } = new AbortController();
  const session = await readGuardian(signal);
  const report = await readAnalysis(childId, singleDay, signal);
  const load = () => readAnalysisTrends(session, report.childId, report.period, signal);

  assert.equal(await load(), null);
  returnedPeriod = defaultPeriod;
  await assert.rejects(load(), TrendsError);
  returnedPeriod = { ...period, timezone: "Asia/Tokyo" };
  await assert.rejects(load(), TrendsError);
  returnedPeriod = period;
  returnedChildId = otherChild;
  await assert.rejects(load(), TrendsError);
  assert.equal(consentReads, 1);
});

test("即使没有练习，能力趋势也保留真实分项与零分，并在回执后重验服务同意", async (t) => {
  const period = { ...defaultPeriod, ...singleDay };
  const scale = {
    scaleVersionId: "38000000-0000-4000-8000-000000000023",
    scaleVersion: 1,
    scaleTitle: "测试能力量表",
    method: "mean",
  } as const;
  const points = [
    assessmentPoint(period, { ...scale, metric: "pronunciationClarity" }, 0),
    assessmentPoint(period, { ...scale, metric: "wordExpression" }, 3),
    assessmentPoint(period, { ...scale, metric: "sentenceExpression", method: "sum" }, 5),
    assessmentPoint(
      period,
      {
        ...scale,
        metric: "wordExpression",
        scaleVersion: 2,
        scaleVersionId: "38000000-0000-4000-8000-000000000024",
      },
      2,
    ),
  ];
  let consents: readonly Consent[] = [serviceConsent];
  let confirmedSession = guardianSessionId;
  let confirmedTime = updatedAt;
  let consentRead = false;
  const childPath = `/api/v1/children/${childId}`;
  const trendPath = `${childPath}/trends`;
  const consentPath = `${childPath}/consents`;
  const fetch = t.mock.method(globalThis, "fetch", async (path: string) => {
    const [endpoint] = path.split("?");
    if (endpoint === "/api/v1/me")
      return consentRead ? guardianReply(confirmedSession, confirmedTime) : guardianReply();
    if (endpoint === `${childPath}/analysis`) return reply({ period, examples: [] });
    if (endpoint === trendPath) return trendReply(period, points);
    assert.equal(endpoint, consentPath);
    consentRead = true;
    return consentReply(consents);
  });
  const { signal } = new AbortController();
  const session = await readGuardian(signal);
  const report = await readAnalysis(childId, singleDay, signal);
  assert.deepEqual(report.examples, []);
  const load = () => {
    consentRead = false;
    return readAnalysisTrends(session, report.childId, report.period, signal);
  };

  assert.deepEqual((await load())?.series, points);
  assert.deepEqual(
    fetch.mock.calls.slice(-4).map((call) => String(call.arguments[0]).split("?")[0]),
    ["/api/v1/me", trendPath, consentPath, "/api/v1/me"],
  );
  confirmedTime = "2026-12-02T18:32:00Z";
  for (const change of [
    { revokedAt: confirmedTime },
    { expiresAt: "2026-12-02T18:31:00Z" },
    { guardianId: otherChild },
    { grantedAt: "2026-12-02T18:33:00Z" },
  ] satisfies readonly Partial<Consent>[]) {
    consents = [{ ...serviceConsent, ...change }];
    await assert.rejects(load(), { status: 403 });
  }
  consents = [];
  await assert.rejects(load(), { status: 403 });
  consents = [serviceConsent];
  confirmedSession = otherChild;
  await assert.rejects(load(), { status: 401 });
});

test("趋势查询取消后，迟到的成功回执无法进入授权核对", async (t) => {
  let respond!: (response: Response) => void;
  let start!: (signal: AbortSignal | null | undefined) => void;
  const delayed = new Promise<Response>((resolve) => (respond = resolve));
  const requested = new Promise<AbortSignal | null | undefined>((resolve) => (start = resolve));
  const fetch = t.mock.method(globalThis, "fetch", (path: string, init?: RequestInit) => {
    if (path === "/api/v1/me") return Promise.resolve(guardianReply());
    assert.equal(path.split("?")[0], `/api/v1/children/${childId}/trends`);
    start(init?.signal);
    return delayed;
  });
  const controller = new AbortController();
  const session = await readGuardian(controller.signal);
  const pending = readAnalysisTrends(session, childId, defaultPeriod, controller.signal);
  const signal = await requested;
  controller.abort();
  assert.equal(signal?.aborted, true);
  respond(trendReply(defaultPeriod));
  await assert.rejects(pending, { name: "AbortError" });
  assert.equal(fetch.mock.callCount(), 3);
});

test("错误类型仅报告所选版本中达到样本条件的实际次数", async (t) => {
  const classificationVersion = "38000000-0000-4000-8000-000000000015";
  const empty = (["substitution", "omission", "addition"] as const).map((kind) => ({
    kind,
    count: null,
    sampleCount: 0,
    minimumSamples: 2,
  }));
  const insufficient = empty.map((item) => ({ ...item, sampleCount: 1 }));
  const counted = empty.map((item) => ({
    ...item,
    count: item.kind === "omission" ? 4 : 0,
    sampleCount: 2,
  }));
  const base: Partial<Analysis> = {
    ...selectedAnalysis,
    errorReason: null,
    errorClassificationVersion: classificationVersion,
    errors: counted,
  };
  let overrides: Partial<Analysis> = {};
  t.mock.method(globalThis, "fetch", async () => reply({ ...base, ...overrides }));
  const { signal } = new AbortController();
  const read = (version = selected.analysisVersion) => readAnalysis(childId, null, signal, version);

  for (const expected of [
    { errorReason: "NO_RESULTS", errors: empty },
    { errorReason: "INSUFFICIENT_SAMPLES", errors: insufficient },
    { errorReason: null, errors: counted },
    { errorReason: "ERROR_TYPES_UNAVAILABLE", errors: [], errorClassificationVersion: null },
  ] as const) {
    overrides = expected;
    const data = await read();
    assert.deepEqual(data.errors, expected.errors);
    assert.equal(data.errorReason, expected.errorReason);
    assert.equal(
      data.errorClassificationVersion,
      "errorClassificationVersion" in expected ? null : classificationVersion,
    );
  }

  const invalid: readonly [string, Partial<Analysis>][] = [
    [
      "无分类记录时冒填零次",
      { errorReason: "NO_RESULTS", errors: empty.map((item) => ({ ...item, count: 0 })) },
    ],
    [
      "样本不足时冒填零次",
      {
        errorReason: "INSUFFICIENT_SAMPLES",
        errors: insufficient.map((item) => ({ ...item, count: 0 })),
      },
    ],
    ["样本达标时仍缺计数", { errors: counted.map((item) => ({ ...item, count: null })) }],
    ["重复错误类型", { errors: counted.map((item) => ({ ...item, kind: "addition" })) }],
    [
      "分类录音数不一致",
      {
        errors: counted.map((item) => ({ ...item, sampleCount: item.kind === "omission" ? 3 : 2 })),
      },
    ],
    [
      "样本门槛不一致",
      {
        errors: counted.map((item) => ({
          ...item,
          minimumSamples: item.kind === "omission" ? 1 : 2,
        })),
      },
    ],
    ["分类录音数超过版本样本数", { errors: counted.map((item) => ({ ...item, sampleCount: 4 })) }],
    [
      "错误次数超过安全整数范围",
      { errors: counted.map((item) => ({ ...item, count: Number.MAX_SAFE_INTEGER + 1 })) },
    ],
    ["缺少分类版本", { errorClassificationVersion: undefined }],
    ["无效分类版本", { errorClassificationVersion: "invalid" }],
    ["未开放分类仍给出分类版本", { errorReason: "ERROR_TYPES_UNAVAILABLE", errors: [] }],
  ];
  for (const [description, change] of invalid) {
    overrides = change;
    await assert.rejects(read(), AnalysisError, description);
  }
  overrides = {};
  await assert.rejects(read("38000000-0000-4000-8000-000000000016"), AnalysisError);
});

test("已取消的查询不采用迟到回执", async (t) => {
  let respond!: (response: Response) => void;
  const response = new Promise<Response>((resolve) => (respond = resolve));
  t.mock.method(globalThis, "fetch", () => response);
  const controller = new AbortController();
  const pending = readAnalysis(childId, null, controller.signal);
  controller.abort();
  respond(reply());
  await assert.rejects(pending, { name: "AbortError" });
});

test("示例剔除跨周期和非法原音，示范必须绑定题目内容版本", async (t) => {
  const examples = [
    { ...example, referenceAudioUrl: `/api/v1/contents/${otherChild}/assets/${assetId}` },
    { ...example, attemptId: itemId, originalAudioUrl: `https://external.invalid${original.path}` },
    { ...example, attemptId: assetId, submittedAt: "2026-12-02T15:59:59Z" },
  ];
  const period = { ...defaultPeriod, ...singleDay };
  t.mock.method(globalThis, "fetch", async () => reply({ period, examples }));
  const data = await readAnalysis(childId, singleDay, new AbortController().signal);
  assert.deepEqual(data.examples, [{ ...example, referenceAudioUrl: null }]);
  assert.equal(data.sampleCount, 0);
  assert.equal(data.confidence, null);
});

test("媒体拒绝外站、歧义路径和其他用途，并以同源不缓存的方式请求", async (t) => {
  const fetch = t.mock.method(globalThis, "fetch", async () => new Response(null, { status: 403 }));
  const { signal } = new AbortController();
  for (const path of [
    `https://external.invalid${original.path}`,
    `//external.invalid${original.path}`,
    `${original.path}#fragment`,
    `${original.path}&purpose=service`,
    original.path.replace("service", "research"),
  ]) {
    await assert.rejects(readAudio({ kind: "original", path }, signal), AnalysisError);
  }
  assert.equal(fetch.mock.callCount(), 0);
  await assert.rejects(readAudio(original, signal), { status: 403 });
  const [path, init] = fetch.mock.calls[0]?.arguments ?? [];
  assert.equal(path, original.path);
  assert.equal(init?.mode, "same-origin");
  assert.equal(init?.credentials, "same-origin");
  assert.equal(init?.cache, "no-store");
  assert.equal(init?.redirect, "error");
});

test("播放由主动操作开始，停止后释放音频且不接收迟到媒体", async (t) => {
  let audio: FakeAudio | undefined;
  class FakeAudio extends EventTarget {
    src = "";
    ended = false;
    played = false;
    paused = false;
    released = false;

    constructor() {
      super();
      audio = this;
    }

    async play(): Promise<void> {
      this.played = true;
    }

    pause(): void {
      this.paused = true;
    }

    removeAttribute(name: string): void {
      if (name === "src") this.src = "";
    }

    load(): void {
      this.released = true;
    }
  }
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, "Audio");
  Object.defineProperty(globalThis, "Audio", { configurable: true, value: FakeAudio });
  t.after(() => {
    if (descriptor) Object.defineProperty(globalThis, "Audio", descriptor);
    else Reflect.deleteProperty(globalThis, "Audio");
  });

  const media = () => new Response("测试用字节", { headers: { "Content-Type": "audio/wav" } });
  const fetch = t.mock.method(globalThis, "fetch", async () => media());
  const revoke = t.mock.method(URL, "revokeObjectURL");
  let status = "";
  let stopAvailable = false;
  const player = new AnalysisAudio(
    (message) => (status = message),
    () => assert.fail("媒体应可读取"),
  );
  const control = (stoppable: boolean) => (stopAvailable = stoppable);
  assert.equal(fetch.mock.callCount(), 0);
  await player.toggle(original, control);
  const first = audio;
  assert.ok(first?.played);
  assert.match(status, /练习原音/);
  assert.equal(stopAvailable, true);
  await player.toggle(original, control);
  assert.equal(stopAvailable, false);
  assert.equal(first.paused && first.released, true);
  assert.equal(first.src, "");
  assert.equal(revoke.mock.callCount(), 1);

  let respond!: (response: Response) => void;
  const pendingMedia = new Promise<Response>((resolve) => (respond = resolve));
  fetch.mock.mockImplementationOnce(() => pendingMedia);
  const pending = player.toggle(reference, control);
  player.stop();
  respond(media());
  await pending;
  assert.equal(audio, first);
  assert.equal(status, "");
  assert.equal(stopAvailable, false);
});

test("示例过滤旧媒体地址，合成参考音重验授权并响应撤权和取消", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const period = { ...defaultPeriod, ...singleDay };
  const syntheticReferenceText = "我想和你一起读书。";
  const synthetic = {
    ...example,
    attemptId: "38000000-0000-4000-8000-000000000017",
    originalAudioUrl: null,
    syntheticReferenceText,
  };
  const unavailable = {
    ...example,
    attemptId: requestId,
    originalAudioUrl: null,
    referenceAudioUrl: `/api/v1/contents/${otherChild}/assets/${assetId}`,
  };
  const scopedReply = (examples: readonly AnalysisExample[]) =>
    reply({ ...selectedAnalysis, period, examples });
  const authorized = () => scopedReply([example, synthetic]);
  let analysisResponse: () => Response | Promise<Response> = () =>
    scopedReply([
      example,
      synthetic,
      unavailable,
      {
        ...example,
        attemptId: assetId,
        originalAudioUrl: `https://external.invalid${original.path}`,
      },
    ]);
  let sessionId = guardianSessionId;
  let analysisReads = 0;
  t.mock.method(globalThis, "fetch", async (path: string, init?: RequestInit) => {
    if (path === "/api/v1/me") return guardianReply(sessionId);
    const query = `start=2026-12-03&end=2026-12-03&analysisVersion=${selected.analysisVersion}`;
    assert.equal(path, `/api/v1/children/${childId}/analysis?${query}`);
    assert.equal(init?.cache, "no-store");
    assert.equal(init?.credentials, "same-origin");
    analysisReads += 1;
    return analysisResponse();
  });
  const { signal } = new AbortController();
  const session = await readGuardian(signal);
  const report = await readAnalysis(childId, singleDay, signal, selected.analysisVersion);
  assert.deepEqual(report.examples, [example, synthetic]);

  class FakeUtterance {
    readonly text: string;
    voice?: { lang: string; localService: boolean };
    onstart?: () => void;
    onend?: () => void;
    constructor(text: string) {
      this.text = text;
    }
  }
  const remote = { lang: "zh-CN", localService: false };
  const local = { lang: "zh-CN", localService: true };
  let voices = [remote, local];
  const spoken: FakeUtterance[] = [];
  const cancel = t.mock.fn();
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, "window");
  Object.defineProperty(globalThis, "window", {
    configurable: true,
    value: {
      SpeechSynthesisUtterance: FakeUtterance,
      speechSynthesis: {
        getVoices: () => voices,
        speak: (utterance: FakeUtterance) => spoken.push(utterance),
        cancel,
      },
    },
  });
  const clip = {
    kind: "synthetic" as const,
    attemptId: synthetic.attemptId,
    itemId: synthetic.itemId,
    contentVersionId: synthetic.contentVersionId,
    text: syntheticReferenceText,
    scope: {
      childId: report.childId,
      period: report.period,
      analysisVersion: report.analysisVersion,
      session,
    },
  };
  let status = "";
  let stoppable = false;
  const denied: number[] = [];
  const player = new AnalysisAudio(
    (message) => (status = message),
    (code) => denied.push(code),
  );
  t.after(() => {
    player.stop();
    if (descriptor) Object.defineProperty(globalThis, "window", descriptor);
    else Reflect.deleteProperty(globalThis, "window");
  });
  const toggle = () => player.toggle(clip, (available) => (stoppable = available));
  assert.equal(spoken.length, 0);

  analysisResponse = authorized;
  await toggle();
  const [utterance] = spoken;
  assert.ok(utterance);
  assert.equal(analysisReads, 2);
  assert.equal(utterance.text, syntheticReferenceText);
  assert.equal(utterance.voice, local);
  assert.doesNotMatch(status, /正在播放|播放结束/);
  utterance.onstart?.();
  assert.equal(status, "正在播放合成参考音");
  assert.equal(stoppable, true);

  const beforeRevocation = cancel.mock.callCount();
  analysisResponse = () => scopedReply([example]);
  t.mock.timers.tick(2000);
  await new Promise<void>((resolve) => setImmediate(resolve));
  assert.deepEqual(denied, [410]);
  assert.ok(cancel.mock.callCount() > beforeRevocation);
  assert.equal(stoppable, false);
  utterance.onend?.();
  assert.equal(status, "");

  for (const changed of [
    { ...synthetic, attemptId: assetId },
    { ...synthetic, itemId: assetId },
    { ...synthetic, contentVersionId: otherChild },
    { ...synthetic, syntheticReferenceText: "已修改的题目" },
  ]) {
    const beforeReplay: number = analysisReads;
    analysisResponse = () => scopedReply([changed]);
    await toggle();
    assert.equal(analysisReads, beforeReplay + 1);
    assert.equal(denied.at(-1), 410);
    assert.equal(spoken.length, 1);
  }

  let respond!: (response: Response) => void;
  const pendingResponse = new Promise<Response>((resolve) => (respond = resolve));
  let reached!: () => void;
  const requestReached = new Promise<void>((resolve) => (reached = resolve));
  analysisResponse = () => {
    reached();
    return pendingResponse;
  };
  const pending = toggle();
  await requestReached;
  player.stop();
  respond(authorized());
  await pending;
  assert.equal(spoken.length, 1);
  assert.equal(status, "");

  analysisResponse = authorized;
  voices = [remote];
  await toggle();
  assert.equal(spoken.length, 1);
  assert.match(status, /无法播放本地合成参考音/);

  voices = [remote, local];
  analysisResponse = () => {
    sessionId = otherChild;
    return authorized();
  };
  await toggle();
  assert.deepEqual(denied, [410, 410, 410, 410, 410, 401]);
  assert.equal(spoken.length, 1);
});
