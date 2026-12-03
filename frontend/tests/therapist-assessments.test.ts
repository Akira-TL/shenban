import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { test } from "node:test";
import { setImmediate } from "node:timers/promises";
import "../src/grants/controller/test-loader.ts";
import "../src/therapist-reports/tests/workflow.test.ts";
import type { AnswerInput } from "../src/therapist-assessments/contracts.ts";

const { completeAssessment, readAssessment, writeAssessmentAnswer } =
  await import("../src/therapist-assessments/api.ts");

const id = (number: number) => `10000000-0000-4000-8000-${String(number).padStart(12, "0")}`;
const scope = { orgId: id(1), childId: id(2) };
const assessmentId = id(3);
const scaleVersionId = id(4);
const questionId = id(5);
const actorId = id(6);
const requestId = id(7);
const timestamp = "2026-12-03T03:00:00Z";
const task = {
  ...scope,
  assessmentId,
  scaleVersionId,
  type: "articulation" as const,
  scaleKind: "demonstration" as const,
  scaleTitle: "测试获准量表",
  reason: "基线观察",
  status: "paused" as const,
  cursor: questionId,
  revision: 3,
  createdBy: actorId,
  createdAt: timestamp,
  updatedAt: timestamp,
  cancelReason: null,
  reportId: null,
};

function reply(
  data: unknown,
  changes: { status?: number; revision?: number; operationId?: string; nextCursor?: string } = {},
): Response {
  const meta = {
    requestId,
    serverTime: timestamp,
    revision: changes.revision ?? null,
    operationId: changes.operationId ?? null,
    nextCursor: changes.nextCursor ?? null,
    hasMore: changes.nextCursor !== undefined,
  };
  return Response.json(
    { data, meta },
    {
      status: changes.status ?? 200,
      headers: { "X-Request-ID": requestId },
    },
  );
}

test("量表失效时仍读取绑定任务与真实答案，拒绝不同儿童的详情", async (t) => {
  const signal = new AbortController().signal;
  const answers = [
    {
      assessmentId,
      questionId,
      observation: "原有观察",
      score: null,
      recordingId: null,
      revision: 1,
    },
  ];
  const fetch = t.mock.method(globalThis, "fetch", async (url: string, options: RequestInit) => {
    assert.equal(url, `/api/v1/assessments/${assessmentId}`);
    assert.equal(new Headers(options.headers).get("X-Organization-ID"), scope.orgId);
    return reply({ assessment: task, answers, scaleAvailable: false, scaleSnapshot: null });
  });
  assert.deepEqual(await readAssessment(scope, assessmentId, signal), {
    assessment: task,
    answers,
    scaleAvailable: false,
    scaleSnapshot: null,
    scoring: null,
  });
  fetch.mock.mockImplementationOnce(async () =>
    reply({
      assessment: { ...task, childId: id(99) },
      answers,
      scaleAvailable: false,
      scaleSnapshot: null,
    }),
  );
  await assert.rejects(readAssessment(scope, assessmentId, signal), /不一致/);
  fetch.mock.mockImplementationOnce(async () =>
    reply({
      assessment: task,
      answers: [{ ...answers[0], assessmentId: id(99) }],
      scaleAvailable: false,
      scaleSnapshot: null,
      scoring: null,
    }),
  );
  await assert.rejects(readAssessment(scope, assessmentId, signal), /不一致/);
});

const membership = {
  membershipId: id(8),
  userId: actorId,
  orgId: scope.orgId,
  role: "therapist",
  actions: ["assessment.write"],
  resources: [scope.childId],
  status: "active",
  expiresAt: "2026-12-04T03:00:00Z",
  revision: 1,
} as const;
const identity = {
  data: {
    userId: actorId,
    identityProvider: "local_research",
    identitySubject: "synthetic-therapist",
    displayName: "测试康复师",
    status: "active",
    verifiedAt: timestamp,
    roles: ["therapist"],
    memberships: [membership],
    guardianChildIds: [],
    capabilities: [],
  },
  meta: {
    requestId,
    serverTime: timestamp,
    sessionId: id(9),
    sessionExpiresAt: membership.expiresAt,
    csrfToken: "test-csrf",
  },
} as const;

function confirmScope(url: string, options: RequestInit, permitted = true): Response | null {
  if (url === "/api/v1/me") return Response.json(identity);
  if (url !== "/api/v1/children?q=&limit=20") return null;
  assert.equal(new Headers(options.headers).get("X-Organization-ID"), scope.orgId);
  return reply([
    {
      childId: scope.childId,
      nickname: "测试儿童",
      ageYears: 7,
      scopes: permitted ? ["assessment.write", "report.read"] : ["plan.read"],
    },
  ]);
}

test("取消结果丢失后用原修订和原键重试，复验失权不发送写请求", async (t) => {
  const { AssessmentActions } = await import("../src/therapist-assessments/actions.ts");
  const cancelled = { ...task, status: "cancelled", cancelReason: "更换方案", revision: 4 };
  const requestKeys: string[] = [];
  let permitted = true;
  t.mock.method(globalThis, "fetch", async (url: string, options: RequestInit) => {
    const authorization = confirmScope(url, options, permitted);
    if (authorization) return authorization;
    if (url === `/api/v1/assessments/${assessmentId}`) {
      return reply({
        assessment: requestKeys.length ? cancelled : task,
        answers: [],
        scaleAvailable: false,
        scaleSnapshot: null,
      });
    }
    assert.equal(url, `/api/v1/assessments/${assessmentId}/transition`);
    assert.equal(options.method, "POST");
    const headers = new Headers(options.headers);
    assert.equal(headers.get("X-Organization-ID"), scope.orgId);
    assert.equal(headers.get("X-CSRF-Token"), "test-csrf");
    const key = headers.get("Idempotency-Key") ?? "";
    assert.match(key, /^[a-f0-9-]{36}$/);
    requestKeys.push(key);
    assert.deepEqual(JSON.parse(String(options.body)), {
      action: "cancel",
      reason: "更换方案",
      expectedRevision: 3,
    });
    if (requestKeys.length === 1) throw new Error("连接中断");
    return reply(cancelled, { operationId: key, revision: 4 });
  });

  const actions = new AssessmentActions(scope, identity, new AbortController().signal);
  await assert.rejects(actions.change(task, "cancel", "  "), /填写取消原因/);
  await assert.rejects(actions.change(task, "cancel", "更换方案"), /连接/);
  assert.equal((await actions.change(task, "cancel", "更换方案")).status, "cancelled");
  assert.equal(requestKeys.length, 2);
  assert.equal(requestKeys[0], requestKeys[1]);
  permitted = false;
  await assert.rejects(actions.change(task, "cancel", "更换方案"), /授权/);
  assert.equal(requestKeys.length, 2);
});

test("详情按任务游标还原题号，量表不可用和终态不允许继续", async () => {
  const { currentQuestion, entryAction } = await import("../src/therapist-assessments/actions.ts");
  const detail = {
    assessment: task,
    answers: [],
    scaleAvailable: true,
    scoring: null,
    scaleSnapshot: {
      scaleId: id(10),
      scaleVersionId,
      version: 2,
      title: task.scaleTitle,
      type: task.type,
      kind: task.scaleKind,
      questions: [
        { questionId: id(11), prompt: "快照第一题", required: false, target: null },
        { questionId, prompt: "快照第二题", required: true, target: "/q/" },
      ],
    },
  };
  assert.equal(currentQuestion(detail)?.number, 2);
  assert.equal(currentQuestion(detail)?.question.prompt, "快照第二题");
  assert.equal(currentQuestion({ ...detail, scaleAvailable: false }), null);
  assert.equal(entryAction(task, false), null);
  assert.equal(entryAction({ ...task, status: "cancelled" }, true), null);
  assert.equal(entryAction({ ...task, status: "completed" }, true), null);
  assert.equal(entryAction(task, true), "resume");
});

const activeDetail = {
  assessment: { ...task, status: "in_progress" as const },
  answers: [],
  scoring: null,
  scaleAvailable: true,
  scaleSnapshot: {
    scaleId: id(10),
    scaleVersionId,
    version: 2,
    title: task.scaleTitle,
    type: task.type,
    kind: task.scaleKind,
    questions: [{ questionId, prompt: "第一题", required: true, target: null }],
  },
};

const professionalDetail = {
  ...activeDetail,
  assessment: { ...activeDetail.assessment, scaleKind: "professional" as const },
  scoring: { minScore: 0, maxScore: 3, instructions: "请按批准规则选择分值" },
  scaleSnapshot: { ...activeDetail.scaleSnapshot, kind: "professional" as const },
};

function rejection(status: number, code: string, message: string): Response {
  return Response.json(
    { error: { code, message, fieldErrors: [], retryable: false, requestId } },
    { status, headers: { "X-Request-ID": requestId } },
  );
}

test("未评分观察的保存结果丢失后复用同一提交，随后只凭推进回执更新游标", async (t) => {
  const { AssessmentActions } = await import("../src/therapist-assessments/actions.ts");
  const { TaskActions } = await import("../src/therapist-assessments/task-actions.ts");
  const signal = new AbortController().signal;
  const child = { childId: scope.childId, nickname: "测试儿童", ageYears: 7 };
  const work = new TaskActions({
    scope,
    child,
    assessmentId,
    signal,
    actions: new AssessmentActions(scope, identity, signal),
    rejectAccess: () => false,
  });
  const observation = "需要先听示范。";
  const answer = {
    assessmentId,
    questionId,
    score: null,
    observation,
    recordingId: null,
    revision: 1,
  };
  const keys: string[] = [];
  let sessionChanged = false;
  t.mock.method(globalThis, "fetch", async (url: string, options: RequestInit) => {
    if (sessionChanged && url === "/api/v1/me") {
      return Response.json({ ...identity, meta: { ...identity.meta, sessionId: id(31) } });
    }
    const authorized = confirmScope(url, options);
    if (authorized) return authorized;
    const taskUrl = `/api/v1/assessments/${assessmentId}`;
    if (url === taskUrl) return reply(professionalDetail, { revision: 3 });
    assert.equal(url, `${taskUrl}/answers/${questionId}`);
    assert.equal(options.method, "PUT");
    const headers = new Headers(options.headers);
    assert.equal(headers.get("X-Organization-ID"), scope.orgId);
    assert.equal(headers.get("X-CSRF-Token"), "test-csrf");
    const operationId = headers.get("Idempotency-Key") ?? "";
    assert.match(operationId, /^[a-f0-9-]{36}$/u);
    keys.push(operationId);
    const payload: unknown = JSON.parse(String(options.body));
    if (keys.length <= 2) {
      assert.deepEqual(payload, { observation, expectedRevision: 3 });
      if (keys.length === 1) throw new Error("回执丢失");
      return reply(
        { answer, cursor: questionId, assessmentRevision: 4 },
        { revision: 4, operationId },
      );
    }
    if (keys.length === 3) {
      assert.deepEqual(payload, { expectedRevision: 4, advance: true });
      return rejection(422, "VALIDATION_FAILED", "请补充当前必答题");
    }
    assert.deepEqual(payload, { score: 2, expectedRevision: 4, advance: true });
    return reply(
      { answer: { ...answer, score: 2, revision: 2 }, cursor: null, assessmentRevision: 5 },
      { revision: 5, operationId },
    );
  });
  const opened = await work.read();
  await assert.rejects(work.answer(opened, questionId, { observation }, false), /连接/);
  const saved = await work.answer(opened, questionId, { observation }, false);
  assert.deepEqual(saved.answers, [answer]);
  assert.equal(saved.assessment.cursor, questionId);
  assert.equal(saved.assessment.revision, 4);
  await assert.rejects(work.answer(saved, questionId, {}, true), /补充当前必答题/);
  assert.equal(saved.assessment.cursor, questionId);
  const advanced = await work.answer(saved, questionId, { score: 2 }, true);
  assert.equal(advanced.answers[0]?.score, 2);
  assert.equal(advanced.assessment.cursor, null);
  assert.equal(advanced.assessment.revision, 5);
  assert.equal(keys[0], keys[1]);
  assert.notEqual(keys[2], keys[3]);
  assert.notEqual(keys[1], keys[2]);
  sessionChanged = true;
  await assert.rejects(work.complete(advanced), { status: 401 });
  assert.equal(keys.length, 4);
});

test("作答回执须绑定原题、提交与任务修订，显式空值清除已保存字段", async (t) => {
  const receipt = { csrfToken: "test-csrf", operationId: id(12) };
  const signal = new AbortController().signal;
  const answer = {
    assessmentId,
    questionId,
    observation: "保留原观察",
    score: null,
    recordingId: null,
    revision: 2,
  };
  const detail = {
    ...professionalDetail,
    answers: [{ ...answer, score: 2, recordingId: id(21), revision: 1 }],
  };
  const data = { answer, cursor: questionId, assessmentRevision: 4 };
  const fetch = t.mock.method(globalThis, "fetch", async (_url: string, options: RequestInit) => {
    assert.deepEqual(JSON.parse(String(options.body)), {
      expectedRevision: 3,
      score: null,
      recordingId: null,
    });
    return reply(data, { revision: 4, operationId: receipt.operationId });
  });
  const write = () =>
    writeAssessmentAnswer(
      detail,
      questionId,
      { expectedRevision: 3, score: null, recordingId: null },
      receipt,
      signal,
    );
  assert.deepEqual(await write(), data);
  for (const response of [
    reply(data, { revision: 5, operationId: receipt.operationId }),
    reply(data, { revision: 4, operationId: id(13) }),
    reply({ ...data, cursor: null }, { revision: 4, operationId: receipt.operationId }),
    reply(
      {
        ...data,
        answer: { ...answer, questionId: id(24) },
      },
      { revision: 4, operationId: receipt.operationId },
    ),
  ]) {
    fetch.mock.mockImplementationOnce(async () => response);
    await assert.rejects(write(), /评估回执/);
  }
});

test("完成读取服务端错误原因，合成任务须取得无草稿的完成回执", async (t) => {
  const receipt = { csrfToken: "test-csrf", operationId: id(12) };
  const signal = new AbortController().signal;
  const pending = { ...activeDetail.assessment, cursor: null };
  const completed = {
    assessmentStatus: "completed",
    reportDraftId: null,
    assessmentRevision: 4,
  };
  const fetch = t.mock.method(globalThis, "fetch", async (url: string, options: RequestInit) => {
    assert.equal(url, `/api/v1/assessments/${assessmentId}/complete`);
    assert.equal(options.method, "POST");
    assert.deepEqual(JSON.parse(String(options.body)), { expectedRevision: 3 });
    return reply(completed, { revision: 4, operationId: receipt.operationId });
  });
  for (const [status, code, message] of [
    [422, "ASSESSMENT_INCOMPLETE", "仍有必答题未完成"],
    [409, "ASSESSMENT_RULE_UNAVAILABLE", "量表未批准可执行的汇总规则"],
  ] as const) {
    fetch.mock.mockImplementationOnce(async () => rejection(status, code, message));
    await assert.rejects(completeAssessment(pending, receipt, signal), { status, code, message });
  }
  fetch.mock.mockImplementationOnce(async () =>
    reply(
      { ...completed, reportDraftId: id(13) },
      { revision: 4, operationId: receipt.operationId },
    ),
  );
  await assert.rejects(completeAssessment(pending, receipt, signal), /评估回执/);
  assert.deepEqual(await completeAssessment(pending, receipt, signal), completed);
});

test("创建要求匹配操作回执，原载荷重试与另一次独立创建使用不同的幂等语义", async (t) => {
  const { AssessmentActions } = await import("../src/therapist-assessments/actions.ts");
  const keys: string[] = [];
  t.mock.method(globalThis, "fetch", async (url: string, options: RequestInit) => {
    const authorization = confirmScope(url, options);
    if (authorization) return authorization;
    assert.equal(url, "/api/v1/assessments");
    assert.equal(options.method, "POST");
    const headers = new Headers(options.headers);
    assert.equal(headers.get("X-Organization-ID"), scope.orgId);
    assert.equal(headers.get("X-CSRF-Token"), "test-csrf");
    const key = headers.get("Idempotency-Key") ?? "";
    keys.push(key);
    assert.deepEqual(JSON.parse(String(options.body)), {
      childId: scope.childId,
      type: "articulation",
      scaleVersionId,
      reason: "首次评估\n补充说明",
    });
    return reply(
      {
        ...task,
        revision: 1,
        status: "pending",
        assessmentId: keys.length === 3 ? id(12) : assessmentId,
        reason: "首次评估\n补充说明",
      },
      { status: 201, revision: 1, operationId: keys.length === 1 ? id(99) : key },
    );
  });
  const actions = new AssessmentActions(scope, identity, new AbortController().signal);
  const input = { type: "articulation", scaleVersionId, reason: " 首次评估\n补充说明 " } as const;
  await assert.rejects(actions.create(input), /回执/);
  assert.equal((await actions.create(input)).assessmentId, assessmentId);
  assert.equal((await actions.create(input)).assessmentId, id(12));
  assert.equal(keys[0], keys[1]);
  assert.notEqual(keys[1], keys[2]);
  assert.equal(keys.length, 3);
});

test("已切换的儿童上下文丢弃迟到的评估写回执", async (t) => {
  const { AssessmentActions } = await import("../src/therapist-assessments/actions.ts");
  const scopeRequest = new AbortController();
  let arrived: () => void = () => {};
  let respond: () => void = () => {};
  const sending = new Promise<void>((resolve) => {
    arrived = resolve;
  });
  t.mock.method(globalThis, "fetch", async (url: string, options: RequestInit) => {
    const authorization = confirmScope(url, options);
    if (authorization) return authorization;
    assert.equal(url, "/api/v1/assessments");
    return new Promise<Response>((resolve) => {
      const operationId = new Headers(options.headers).get("Idempotency-Key") ?? "";
      respond = () =>
        resolve(
          reply(
            { ...task, status: "pending", revision: 1 },
            { status: 201, revision: 1, operationId },
          ),
        );
      arrived();
    });
  });
  const actions = new AssessmentActions(scope, identity, scopeRequest.signal);
  const pending = actions.create({ type: "articulation", scaleVersionId, reason: "再次评估" });
  await sending;
  scopeRequest.abort();
  respond();
  await assert.rejects(pending, { name: "AbortError" });
});

test("评分等待观察回执，离开前保存失败保留草稿且允许原键重试", async (t) => {
  class Control extends EventTarget {
    dataset = {};
    value = "";
    textContent = "";
    hidden = false;
    disabled = false;
    readOnly = false;
    open = false;
    setAttribute(): void {}
    removeAttribute(): void {}
    replaceChildren(): void {}
    focus(): void {}
    showModal(): void {
      this.open = true;
    }
    close(): void {
      this.open = false;
    }
  }
  const controls = new Map<string, Control>();
  const control = (name: string) => {
    const element = controls.get(name) ?? new Control();
    controls.set(name, element);
    return element;
  };
  const destination = `/therapist/assessments?${new URLSearchParams(scope)}`;
  const taskQuery = new URLSearchParams({ ...scope, assessmentId });
  const location = Object.assign(
    new URL(`https://localhost/therapist/assessments/task?${taskQuery}`),
    {
      assign: t.mock.fn((_path: string) => {}),
    },
  );
  const window = new EventTarget();
  const document = {
    body: { append() {} },
    referrer: "",
    getElementById: control,
    createElement: () => new Control(),
  };
  const globals = {
    window,
    document,
    location,
    Option: class extends Control {
      constructor(text: string, value: string) {
        super();
        this.textContent = text;
        this.value = value;
      }
    },
    HTMLElement: Control,
    HTMLAnchorElement: Control,
    HTMLButtonElement: Control,
    HTMLDialogElement: Control,
    HTMLFormElement: Control,
    HTMLInputElement: Control,
    HTMLFieldSetElement: Control,
    HTMLProgressElement: Control,
    HTMLSelectElement: Control,
    HTMLTextAreaElement: Control,
  };
  const originals = Object.keys(globals).map(
    (name) => [name, Object.getOwnPropertyDescriptor(globalThis, name)] as const,
  );
  for (const [name, value] of Object.entries(globals)) {
    Object.defineProperty(globalThis, name, { value, configurable: true });
  }
  const styles = registerHooks({
    load(url, context, next) {
      if (url.endsWith(".css")) return { format: "module", source: "", shortCircuit: true };
      if (url.endsWith("/therapist-assessments/audio/index.ts")) {
        return {
          format: "module",
          source: "export class AssessmentAudio { bind() {} clear() {} }",
          shortCircuit: true,
        };
      }
      return next(url, context);
    },
  });
  t.after(() => {
    window.dispatchEvent(new Event("pagehide"));
    styles.deregister();
    for (const [name, descriptor] of originals) {
      if (descriptor) Object.defineProperty(globalThis, name, descriptor);
      else Reflect.deleteProperty(globalThis, name);
    }
  });
  t.mock.timers.enable({ apis: ["setTimeout"] });
  let release = () => {};
  const firstWrite = new Promise<void>((resolve) => {
    release = resolve;
  });
  const writes: { body: AnswerInput; key: string }[] = [];
  const taskUrl = `/api/v1/assessments/${assessmentId}`;
  const reportId = id(37);
  let completion: "demonstration" | "professional" | null = null;
  let answer = {
    assessmentId,
    questionId,
    score: null as number | null,
    observation: "",
    recordingId: null,
    revision: 0,
  };
  t.mock.method(globalThis, "fetch", async (url: string, options: RequestInit) => {
    const authorized = confirmScope(url, options);
    if (authorized) return authorized;
    if (url === taskUrl) {
      if (!completion) return reply(professionalDetail, { revision: 3 });
      const original = completion === "professional" ? professionalDetail : activeDetail;
      return reply(
        {
          ...original,
          assessment: { ...original.assessment, cursor: null },
          answers: [answer],
        },
        { revision: 3 },
      );
    }
    if (url === `${taskUrl}/complete`) {
      const headers = new Headers(options.headers);
      assert.ok(completion);
      assert.equal(options.method, "POST");
      assert.equal(headers.get("X-Organization-ID"), scope.orgId);
      assert.equal(headers.get("X-CSRF-Token"), "test-csrf");
      assert.deepEqual(JSON.parse(String(options.body)), { expectedRevision: 3 });
      const operationId = headers.get("Idempotency-Key") ?? "";
      assert.match(operationId, /^[a-f0-9-]{36}$/u);
      return reply(
        {
          assessmentStatus: "completed",
          reportDraftId: completion === "professional" ? reportId : null,
          assessmentRevision: 4,
        },
        { revision: 4, operationId },
      );
    }
    assert.equal(url, `${taskUrl}/answers/${questionId}`);
    const key = new Headers(options.headers).get("Idempotency-Key") ?? "";
    const body: AnswerInput = JSON.parse(String(options.body));
    writes.push({ body, key });
    if (writes.length === 1) await firstWrite;
    if (writes.length === 4) return rejection(503, "SERVICE_UNAVAILABLE", "暂时无法保存观察");
    answer = {
      ...answer,
      observation: body.observation ?? answer.observation,
      score: body.score === undefined ? answer.score : body.score,
      revision: answer.revision + 1,
    };
    const revision = body.expectedRevision + 1;
    return reply(
      { answer, cursor: questionId, assessmentRevision: revision },
      { operationId: key, revision },
    );
  });
  await import("../src/therapist-assessments/task.ts");
  await setImmediate();
  assert.equal(control("assessment-task").hidden, false);
  const click = (id: string) => {
    const event = Object.assign(new Event("click", { cancelable: true }), { button: 0 });
    return control(id).dispatchEvent(event);
  };
  const observation = control("assessment-observation");
  observation.value = "先听示范";
  observation.dispatchEvent(new Event("input"));
  t.mock.timers.tick(799);
  assert.equal(writes.length, 0);
  t.mock.timers.tick(1);
  await setImmediate();
  assert.deepEqual(writes[0]?.body, { observation: "先听示范", expectedRevision: 3 });
  const score = control("assessment-score");
  score.value = "2";
  score.dispatchEvent(new Event("input"));
  await setImmediate();
  assert.equal(writes.length, 1);
  score.dispatchEvent(new Event("change"));
  await setImmediate();
  assert.equal(writes.length, 1);
  release();
  await setImmediate();
  assert.deepEqual(writes[1]?.body, { score: 2, expectedRevision: 4 });
  click("assessment-clear-score");
  await setImmediate();
  assert.deepEqual(writes[2]?.body, { score: null, expectedRevision: 5 });

  observation.value = "离开前保存";
  observation.dispatchEvent(new Event("input"));
  assert.equal(click("assessment-back"), false);
  const dialog = control("assessment-leave-dialog");
  assert.equal(dialog.open, true);
  click("assessment-leave-stay");
  assert.equal(dialog.open, false);
  assert.equal(observation.value, "离开前保存");
  assert.equal(click("assessment-back"), false);
  t.mock.timers.tick(800);
  assert.equal(writes.length, 3);
  click("assessment-leave-save");
  await setImmediate();
  assert.equal(location.assign.mock.callCount(), 0);
  assert.equal(dialog.open, false);
  assert.equal(observation.value, "离开前保存");
  assert.equal(observation.readOnly, false);
  assert.equal(control("assessment-save-answer").disabled, false);
  assert.match(control("assessment-task-feedback").textContent, /暂时无法保存观察/u);
  assert.equal(click("assessment-back"), false);
  click("assessment-leave-save");
  await setImmediate();
  assert.deepEqual(writes[4]?.body, { observation: "离开前保存", expectedRevision: 6 });
  assert.equal(writes[3]?.key, writes[4]?.key);
  assert.equal(location.assign.mock.calls[0]?.arguments[0], destination);

  observation.value = "这段只留在草稿里";
  observation.dispatchEvent(new Event("input"));
  const childPicker = control("assessment-child");
  const otherChild = id(28);
  childPicker.value = otherChild;
  childPicker.dispatchEvent(new Event("change"));
  assert.equal(childPicker.value, scope.childId);
  assert.equal(dialog.open, true);
  click("assessment-leave-discard");
  await setImmediate();
  assert.equal(writes.length, 5);
  const childQuery = new URLSearchParams({ ...scope, childId: otherChild });
  assert.equal(location.assign.mock.calls[1]?.arguments[0], `/therapist/assessments?${childQuery}`);

  await t.test("完成回执决定留在作答历史或打开对应报告草稿", async () => {
    const completedReport = control("assessment-report");
    completion = "demonstration";
    window.dispatchEvent(new Event("popstate"));
    await setImmediate();
    assert.equal(control("assessment-complete").hidden, false);
    click("assessment-complete");
    await setImmediate();
    assert.equal(completedReport.hidden, true);
    assert.equal(location.assign.mock.callCount(), 2);
    assert.equal(control("assessment-review-question").value, questionId);
    assert.equal(observation.value, answer.observation);
    assert.equal(observation.readOnly, true);

    completion = "professional";
    window.dispatchEvent(new Event("popstate"));
    await setImmediate();
    click("assessment-complete");
    await setImmediate();
    assert.equal(completedReport.hidden, false);
    assert.equal(
      location.assign.mock.calls[2]?.arguments[0],
      `/therapist/reports?${new URLSearchParams({ ...scope, reportId })}`,
    );
  });
});
