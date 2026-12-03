import assert from "node:assert/strict";
import { test } from "node:test";
import "../src/grants/controller/test-loader.ts";

const { readAssessment } = await import("../src/therapist-assessments/api.ts");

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
  const answers = [{ questionId, observation: "原有观察" }];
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
      scopes: permitted ? ["assessment.write"] : ["plan.read"],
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
