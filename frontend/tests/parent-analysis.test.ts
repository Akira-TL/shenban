import assert from "node:assert/strict";
import { test } from "node:test";
import {
  AnalysisError,
  readAnalysis,
  readAudio,
  type AudioClip,
} from "../src/parent-analysis/api.ts";
import { AnalysisAudio } from "../src/parent-analysis/audio.ts";
import {
  prefilledDates,
  type Analysis,
  type AnalysisExample,
  type AnalysisVersion,
} from "../src/parent-analysis/contracts.ts";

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

test("错误类型仅报告所选版本中达到样本条件的实际次数", async (t) => {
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
