import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { test } from "node:test";
import {
  completeUpload,
  prepareUpload,
  putUpload,
  readAssessmentRecordingContext,
  readProcessingJob,
  reserveUpload,
} from "../client.ts";
import {
  base,
  child,
  clip,
  config,
  consent,
  context,
  deferred,
  id,
  job,
  jobId,
  mode,
  record,
  reply,
  reservation,
  session,
  setup,
  upload,
  workspace,
} from "./fixtures.ts";

test("未明确提交时只读工作区和用途，计时及幅值来自输入帧，结束只得到本页草稿", async (t) => {
  const { flow, capture, writes } = setup(t);
  await flow.open();
  assert.equal(capture.starts, 0);
  await flow.start();
  assert.equal(flow.durationMs, 0);
  assert.deepEqual(flow.levels, []);
  capture.options?.frame?.({ durationMs: 196, amplitude: 0.125 });
  assert.equal(flow.durationMs, 196);
  assert.deepEqual(flow.levels, [0.125]);
  await flow.finish();
  assert.equal(flow.phase, "review");
  assert.equal(flow.durationMs, 200);
  await flow.cancel();
  await flow.submit();
  assert.deepEqual(writes(), []);
});

test("明确提交按真实字节预留、原样上传、完成，202后从任务读取处理结果", async (t) => {
  const gate = deferred<Response>();
  const started = deferred<void>();
  const { flow, writes } = setup(t, ({ url }) => {
    if (url.endsWith(jobId)) {
      started.resolve();
      return gate.promise;
    }
  });
  await record(flow);
  const sending = flow.submit();
  await flow.submit();
  await started.promise;
  assert.equal(flow.phase, "processing");
  assert.equal(flow.job, null);
  const requests = writes();
  assert.deepEqual(
    requests.map(({ url, init }) => [url, init.method]),
    [
      [base, "POST"],
      [reservation.uploadUrl, "PUT"],
      [`${base}/${upload}/complete`, "POST"],
    ],
  );
  const digest = createHash("sha256")
    .update(new Uint8Array(await clip().arrayBuffer()))
    .digest("hex");
  assert.deepEqual(JSON.parse(String(requests[0]?.init.body)), {
    childId: child,
    purpose: "service",
    consentId: consent,
    mime: "audio/wav",
    byteSize: 6444,
    expectedDurationMs: 200,
    sha256: digest,
  });
  assert.deepEqual(JSON.parse(String(requests[2]?.init.body)), { sha256: digest });
  const bytes = requests[1]?.init.body;
  assert.ok(bytes instanceof Blob);
  assert.equal(bytes.size, 6444);
  for (const { init } of requests) {
    assert.equal(init.redirect, "error");
    assert.equal(init.credentials, "same-origin");
    assert.equal(new Headers(init.headers).get("X-CSRF-Token"), "test-scoped-token");
  }
  gate.resolve(reply(job("succeeded", 3), 200, 3));
  await sending;
  assert.equal(flow.phase, "succeeded");
});

test("缺用途配置或仅允许固定测试音时，不申请麦克风也不上传", async (t) => {
  let fixtureOnly = true;
  const { flow, capture, calls } = setup(t, ({ url }) =>
    url === config
      ? reply({
          ...context,
          fixtureOnly,
          available: fixtureOnly,
          reason: fixtureOnly ? null : "扫描服务不可用",
        })
      : undefined,
  );
  await flow.open();
  await flow.start();
  assert.equal(flow.phase, "unavailable");
  fixtureOnly = false;
  await flow.open();
  await flow.start();
  assert.match(flow.message, /扫描服务/);
  assert.equal(capture.starts, 0);
  assert.ok(calls.every(({ url }) => url === workspace || url === config));
});

test("工作区未启用录音能力时保留文字和短语，不能用用途配置补授权", async (t) => {
  const { flow, capture, calls } = setup(t, ({ url }) =>
    url === workspace ? mode(undefined, child, false) : undefined,
  );
  await flow.open();
  await flow.start();
  assert.equal(flow.phase, "unavailable");
  assert.match(flow.message, /打字.*快捷短语/);
  assert.equal(capture.starts, 0);
  assert.ok(calls.every((call) => call.url === workspace));
});

test("核验期间会话被替换或明确提交前同意改变，丢弃旧儿童草稿", async (t) => {
  let reads = 0;
  let switchSession = true;
  let changedConsent = false;
  const { flow, capture, writes } = setup(t, ({ url }) => {
    if (url === workspace) return mode(switchSession && ++reads === 2 ? id(25) : undefined);
    if (url === config && changedConsent) return reply({ ...context, consentId: id(35) });
  });
  await flow.open();
  assert.equal(flow.phase, "unavailable");
  assert.equal(capture.starts, 0);
  switchSession = false;
  await record(flow);
  changedConsent = true;
  await flow.submit();
  assert.equal(flow.phase, "unavailable");
  assert.equal(flow.durationMs, 0);
  assert.deepEqual(writes(), []);
});

test("无音频帧、纯静音与权限拒绝都不会触发服务端队列", async (t) => {
  const { flow, capture, writes } = setup(t);
  await flow.open();
  capture.failure = "没有获得麦克风权限";
  await flow.start();
  assert.match(flow.message, /麦克风权限/);
  capture.failure = "";
  capture.wav = new Blob([], { type: "audio/wav" });
  await flow.start();
  await flow.finish();
  assert.equal(flow.phase, "interrupted");
  capture.wav = clip(0);
  await flow.start();
  await flow.finish();
  await flow.submit();
  assert.match(flow.message, /静音/);
  assert.equal(writes().length, 0);
});

test("滑动取消、系统中断、离页和迟到采样都不保留音频", async (t) => {
  const { flow, capture, writes } = setup(t);
  await flow.open();
  await flow.start();
  const first = capture.options;
  flow.interrupt();
  first?.frame?.({ durationMs: 300, amplitude: 0.7 });
  assert.equal(flow.phase, "interrupted");
  assert.deepEqual(flow.levels, []);
  await flow.start();
  capture.options?.interrupted?.("音轨中断");
  assert.match(flow.message, /音轨中断/);
  await flow.start();
  flow.suspend();
  capture.options?.frame?.({ durationMs: 300, amplitude: 0.7 });
  assert.equal(flow.active, false);
  assert.equal(writes().length, 0);
});

test("上传时离页终止请求并取消已知预留，迟到的204不能触发完成请求", async (t) => {
  const gate = deferred<Response>(),
    began = deferred<void>();
  const { flow, calls } = setup(t, ({ url }) => {
    if (url === reservation.uploadUrl) {
      began.resolve();
      return gate.promise;
    }
  });
  await record(flow);
  const sending = flow.submit();
  await began.promise;
  flow.suspend();
  assert.equal(calls.find((c) => c.init.method === "PUT")?.init.signal?.aborted, true);
  gate.resolve(new Response(null, { status: 204 }));
  await sending;
  assert.equal(flow.active, false);
  assert.equal(calls.filter((c) => c.url.endsWith("/complete")).length, 0);
  assert.ok(calls.some((c) => c.init.method === "DELETE" && c.url === `${base}/${upload}`));
});

test("练习录音预留重试使用同一幂等键和构造时的绑定", async (t) => {
  const expected = { trainingSessionId: id(80), itemId: id(81), attemptId: id(82) };
  const practice = { ...expected };
  let reserveAttempts = 0;
  const { flow, writes } = setup(
    t,
    ({ url }) => {
      if (url === base && reserveAttempts++ === 0) throw new TypeError("响应丢失");
    },
    { purpose: "service", practice },
  );
  await record(flow);
  await flow.submit();
  assert.equal(flow.phase, "upload-error");
  practice.itemId = id(83);
  await flow.submit();
  assert.equal(flow.phase, "succeeded");

  const [first, retry] = writes().filter(({ url }) => url === base);
  assert.ok(first && retry);
  const body: { practice: typeof practice } = JSON.parse(String(first.init.body));
  assert.deepEqual(body.practice, expected);
  assert.equal(retry.init.body, first.init.body);
  const key = new Headers(first.init.headers).get("Idempotency-Key");
  assert.ok(key && new Headers(retry.init.headers).get("Idempotency-Key") === key);
});

test("完成响应丢失，显式重试沿用同一键，只重试完成步骤", async (t) => {
  let completes = 0;
  const keys: (string | null)[] = [];
  const { flow, writes } = setup(t, ({ url, init }) => {
    if (url.endsWith("/complete")) {
      keys.push(new Headers(init.headers).get("Idempotency-Key"));
      if (++completes === 1) throw new TypeError("响应丢失");
    }
  });
  await record(flow);
  await flow.submit();
  assert.equal(flow.phase, "upload-error");
  await flow.submit();
  assert.equal(flow.phase, "succeeded");
  assert.deepEqual(
    writes().map((c) => c.init.method),
    ["POST", "PUT", "POST", "POST"],
  );
  assert.ok(keys[0] && keys[0] === keys[1]);
});

test("服务端处理失败和任务查询失败分别显示，取消冲突后读取实际终态", async (t) => {
  let stage = 0;
  const { flow, writes } = setup(t, ({ url, init }) => {
    if (init.method === "DELETE") return new Response(null, { status: 409 });
    if (url.endsWith(jobId)) {
      if (!stage++) return new Response(null, { status: 503 });
      const value = stage === 2 ? job("running", 2) : job("failed", 3);
      return reply(value, 200, value.revision);
    }
  });
  await record(flow);
  await flow.submit();
  assert.equal(flow.phase, "job-error");
  await flow.queryJob();
  assert.equal(flow.phase, "processing");
  await flow.cancel();
  assert.equal(flow.phase, "failed");
  assert.equal(flow.job?.errorCode, "NO_AUDIO");
  assert.equal(writes().filter((c) => c.url === base).length, 1);
});

test("恶意上传路径和串儿童任务回执均被拒绝", async (t) => {
  let wrongUrl = true;
  const { flow, calls } = setup(t, ({ url }) => {
    if (url === base && wrongUrl)
      return reply({ ...reservation, uploadUrl: "https://outside.invalid/content" }, 201);
    if (url.endsWith(jobId)) return reply({ ...job("succeeded"), childId: id(19) }, 200, 2);
  });
  await record(flow);
  await flow.submit();
  assert.equal(flow.phase, "upload-error");
  assert.ok(calls.every((c) => !c.url.includes("outside.invalid")));
  wrongUrl = false;
  await flow.submit();
  assert.equal(flow.phase, "job-error");
  assert.equal(flow.job, null);
});

test("跟读录音以适配用途核验、预留和读取处理回执", async (t) => {
  const purpose = "recognition_adaptation";
  const captureContext = config.replace("purpose=service", `purpose=${purpose}`);
  let echoedPurpose: "service" | typeof purpose = "service";
  const { flow, calls, writes } = setup(
    t,
    ({ url }) => {
      if (url === workspace) return mode(session, child, false);
      if (url === captureContext) return reply({ ...context, purpose });
      if (url.endsWith(jobId)) {
        const value = job("succeeded");
        return reply(
          { ...value, inputSnapshot: { ...value.inputSnapshot, purpose: echoedPurpose } },
          200,
          2,
        );
      }
    },
    { purpose, sessionId: session, consentId: consent },
  );
  await record(flow);
  assert.equal(flow.phase, "review");
  assert.deepEqual(writes(), []);
  await flow.submit();
  assert.equal(flow.phase, "job-error");
  assert.equal(JSON.parse(String(writes()[0]?.init.body)).purpose, purpose);
  assert.ok(calls.every(({ url }) => url !== config));
  echoedPurpose = purpose;
  await flow.queryJob();
  assert.equal(flow.phase, "succeeded");
  assert.equal(flow.job?.resultRef, id(7));
  assert.equal(writes().filter((call) => call.url === base).length, 1);
});

test("跟读录音拒绝和采集草稿绑定不一致的录音同意", async (t) => {
  const purpose = "recognition_adaptation";
  const captureContext = config.replace("purpose=service", `purpose=${purpose}`);
  const { flow, capture, writes } = setup(
    t,
    ({ url }) =>
      url === captureContext ? reply({ ...context, purpose, consentId: id(99) }) : undefined,
    { purpose, sessionId: session, consentId: consent },
  );
  await flow.open();
  await flow.start();
  assert.equal(flow.phase, "unavailable");
  assert.match(flow.message, /录音用途同意已变化/);
  assert.equal(capture.starts, 0);
  assert.deepEqual(writes(), []);
});

const adaptationPurpose = "recognition_adaptation";
const adaptationPath = config.replace("purpose=service", `purpose=${adaptationPurpose}`);
const adaptationContext = {
  ...context,
  purpose: adaptationPurpose,
  maxDurationMs: 60_000,
  maxBytes: 1_920_044,
} as const;

test("识别适配按服务端限额提交完整的 60 秒录音", async (t) => {
  const timeouts: number[] = [];
  const timeout = t.mock.method(AbortSignal, "timeout");
  const { flow, capture, writes } = setup(
    t,
    ({ url, init }) => {
      if (url === adaptationPath) return reply(adaptationContext);
      if (init.method && init.method !== "GET")
        timeouts.push(timeout.mock.calls.at(-1)?.arguments[0] ?? 0);
      if (url.endsWith(jobId)) return reply(job("succeeded", 2, adaptationPurpose), 200, 2);
    },
    { purpose: adaptationPurpose, sessionId: session, consentId: consent },
  );
  capture.wav = clip(0.5, 960_000);
  await record(flow);
  assert.equal(flow.phase, "review");
  assert.equal(flow.durationMs, 60_000);
  assert.equal(flow.fitsUpload, true);
  assert.deepEqual(writes(), []);
  await flow.submit();
  assert.equal(flow.phase, "succeeded");
  const [reserve, put, complete] = writes();
  assert.deepEqual(timeouts, [15_000, 30_000, 15_000]);
  const input: unknown = JSON.parse(String(reserve?.init.body));
  assert.ok(input && typeof input === "object" && "sha256" in input);
  assert.ok(typeof input.sha256 === "string");
  assert.deepEqual(input, {
    childId: child,
    purpose: adaptationPurpose,
    consentId: consent,
    mime: "audio/wav",
    byteSize: 1_920_044,
    expectedDurationMs: 60_000,
    sha256: input.sha256,
  });
  assert.match(input.sha256, /^[0-9a-f]{64}$/);
  assert.equal(put?.init.body, capture.wav);
  assert.equal(new Headers(put?.init.headers).get("Content-Type"), "audio/wav");
  assert.deepEqual(JSON.parse(String(complete?.init.body)), { sha256: input.sha256 });
});

test("上传失败后重试时用最新字节限额核对已准备的录音", async (t) => {
  let maxBytes = 1_920_044;
  const { flow, capture, writes } = setup(
    t,
    ({ url }) => {
      if (url === adaptationPath) return reply({ ...adaptationContext, maxBytes });
      if (url === reservation.uploadUrl) throw new TypeError("上传连接中断");
    },
    { purpose: adaptationPurpose, localMaximumMs: 60_000 },
  );
  capture.wav = clip(0.5, 640_000);
  await record(flow);
  await flow.submit();
  assert.equal(flow.phase, "upload-error");
  maxBytes = 960_044;
  await flow.submit();
  assert.equal(flow.phase, "failed");
  assert.deepEqual(
    writes().map(({ init }) => init.method),
    ["POST", "PUT", "DELETE"],
  );
});

for (const { label, limits, frames } of [
  { label: "时长", limits: { maxDurationMs: 45_250 }, frames: 724_000 },
  { label: "字节数", limits: { maxBytes: 1_280_045 }, frames: 640_000 },
]) {
  test(`补采按较小的${label}限额阻止超出一帧的上传，限额内可以提交`, async (t) => {
    const { flow, capture, writes } = setup(
      t,
      ({ url }) => {
        if (url === adaptationPath) return reply({ ...adaptationContext, ...limits });
        if (url.endsWith(jobId)) return reply(job("succeeded", 2, adaptationPurpose), 200, 2);
      },
      { purpose: adaptationPurpose, localMaximumMs: 60_000 },
    );
    capture.wav = clip(0.5, frames + 1);
    await record(flow);
    assert.equal(capture.options?.maximumMs, 60_000);
    assert.equal(flow.reviewAudio, capture.wav);
    assert.equal(flow.fitsUpload, false);
    await flow.submit();
    assert.deepEqual(writes(), []);

    await flow.cancel();
    capture.wav = clip(0.5, frames);
    await flow.start();
    await flow.finish();
    assert.equal(flow.fitsUpload, true);
    await flow.submit();
    assert.equal(flow.phase, "succeeded");
  });
}

test("普通表达带本机 60 秒设置时仍只采集和提交 30 秒以内的录音", async (t) => {
  const { flow, capture, writes } = setup(t, undefined, {
    purpose: "service",
    localMaximumMs: 60_000,
  });
  capture.wav = clip(0.5, 480_001);
  await record(flow);
  assert.equal(capture.options?.maximumMs, 30_000);
  assert.equal(flow.fitsUpload, false);
  await flow.submit();
  assert.deepEqual(writes(), []);

  await flow.cancel();
  capture.wav = clip(0.5, 480_000);
  await flow.start();
  await flow.finish();
  await flow.submit();
  assert.equal(flow.phase, "succeeded");
  const input: unknown = JSON.parse(String(writes()[0]?.init.body));
  assert.partialDeepStrictEqual(input, {
    purpose: "service",
    byteSize: 960_044,
    expectedDurationMs: 30_000,
  });
});

for (const { label, path, purpose, response } of [
  {
    label: "表达时长越界",
    path: config,
    purpose: "service",
    response: { ...context, maxDurationMs: 30_001 },
  },
  {
    label: "表达字节数越界",
    path: config,
    purpose: "service",
    response: { ...context, maxBytes: 960_045 },
  },
  { label: "表达返回适配用途", path: config, purpose: "service", response: adaptationContext },
  {
    label: "识别适配时长越界",
    path: adaptationPath,
    purpose: adaptationPurpose,
    response: { ...adaptationContext, maxDurationMs: 60_001 },
  },
  {
    label: "识别适配字节数越界",
    path: adaptationPath,
    purpose: adaptationPurpose,
    response: { ...adaptationContext, maxBytes: 1_920_045 },
  },
] as const) {
  test(`拒绝无效录音上传契约（${label}）`, async (t) => {
    const { flow, capture, writes } = setup(
      t,
      ({ url }) => (url === path ? reply(response) : undefined),
      { purpose, localMaximumMs: 60_000 },
    );
    await record(flow);
    assert.equal(flow.phase, "unavailable");
    assert.equal(capture.starts, 0);
    assert.deepEqual(writes(), []);
  });
}

test("60 秒评估录音按机构和题目预留，复用上传地址与作业接口", async (t) => {
  const assessment = { orgId: id(20), assessmentId: id(21), questionId: id(22) };
  const path = `/api/v1/assessments/${assessment.assessmentId}/questions/${assessment.questionId}/recording-context`;
  const csrf = "assessment-csrf";
  const reserveKey = id(23);
  const completeKey = id(24);
  const assessmentContext = { ...context, maxDurationMs: 60_000, maxBytes: 1_920_044 };
  const { calls } = setup(t, ({ url }) => (url === path ? reply(assessmentContext) : undefined));
  const signal = new AbortController().signal;
  const policy = await readAssessmentRecordingContext(assessment, child, signal);
  const scope = { assessment, childId: child, sessionId: session, csrf, context: policy.data };
  const payload = await prepareUpload(clip(0.5, 960_000), scope);
  assert.equal(payload.durationMs, 60_000);
  assert.equal(payload.wav.size, 1_920_044);
  const item = await reserveUpload(scope, payload, reserveKey, signal);
  const timeout = AbortSignal.timeout.bind(AbortSignal);
  const timeouts: number[] = [];
  t.mock.method(AbortSignal, "timeout", (ms: number) => {
    timeouts.push(ms);
    return timeout(ms);
  });
  await putUpload(scope, item, payload.wav, signal);
  assert.deepEqual(timeouts, [60_000]);
  const accepted = await completeUpload(scope, item.uploadId, payload.sha256, completeKey, signal);
  const result = await readProcessingJob(scope, item.uploadId, accepted, signal);
  assert.equal(result.resultRef, id(7));
  assert.deepEqual(
    calls.map(({ url }) => url),
    [path, base, reservation.uploadUrl, `${base}/${upload}/complete`, `/api/v1/jobs/${jobId}`],
  );
  assert.deepEqual(
    calls.map(({ init }) => init.method),
    ["GET", "POST", "PUT", "POST", "GET"],
  );
  const headers = calls.map(({ init }) => new Headers(init.headers));
  assert.deepEqual(
    headers.map((header) => header.get("X-Organization-ID")),
    Array(5).fill(assessment.orgId),
  );
  assert.deepEqual(
    headers.map((header) => header.get("X-CSRF-Token")),
    [null, csrf, csrf, csrf, null],
  );
  assert.deepEqual(
    headers.map((header) => header.get("Idempotency-Key")),
    [null, reserveKey, null, completeKey, null],
  );
  assert.deepEqual(JSON.parse(String(calls[1]?.init.body)), {
    assessment,
    childId: child,
    purpose: "service",
    consentId: consent,
    mime: "audio/wav",
    byteSize: payload.wav.size,
    expectedDurationMs: payload.durationMs,
    sha256: payload.sha256,
  });
  assert.equal(calls[2]?.init.body, payload.wav);
  assert.deepEqual(JSON.parse(String(calls[3]?.init.body)), { sha256: payload.sha256 });
});

for (const [label, invalidContext] of [
  ["其他儿童", { ...context, childId: id(25) }],
  ["其他录音用途", adaptationContext],
  ["超过 60 秒", { ...context, maxDurationMs: 60_001 }],
  ["超过字节上限", { ...context, maxBytes: 1_920_045 }],
] as const) {
  test(`评估录音拒绝无效上下文（${label}）`, async (t) => {
    const assessment = { orgId: id(20), assessmentId: id(21), questionId: id(22) };
    const path = `/api/v1/assessments/${assessment.assessmentId}/questions/${assessment.questionId}/recording-context`;
    const { writes } = setup(t, ({ url }) => (url === path ? reply(invalidContext) : undefined));
    await assert.rejects(
      readAssessmentRecordingContext(assessment, child, new AbortController().signal),
      /对象、版本或内容不完整/,
    );
    assert.deepEqual(writes(), []);
  });
}
