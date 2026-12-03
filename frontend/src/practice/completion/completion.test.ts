import assert from "node:assert/strict";
import { test } from "node:test";
import { readSession } from "../api/sessions.ts";
import { boundChild, PracticeError } from "../api/transport.ts";
import { completionCommand, readCompletion, sendCompletion } from "./api.ts";
import type { CompletionCommand, CompletionReceipt, CompletionScope } from "./api.ts";
import { clearPending, keepPending, readPending } from "./pending.ts";

const childId = "83d258e0-f7b8-48d5-93c3-6c2034fff819";
const sessionId = "28895d16-3663-4fbc-8619-cb3eb89baafa";
const requestId = "c7a3f185-06a0-4875-a256-a21a074a6252";
const trainingSessionId = "62291518-b4fa-4e53-8c2b-beabc7687c81";
const contentVersionId = "2bef8a1a-422a-4979-a383-385a31d641b7";
const otherChild = "081091eb-f925-4dca-83cb-3d5ee1b0cd1e";
const serverTime = "2026-12-03T01:00:00Z";
const csrfToken = "current-csrf";
const trainingPath = `/api/v1/training-sessions/${trainingSessionId}`;
const scope: CompletionScope = {
  childId,
  sessionId,
  trainingSessionId,
  contentVersionId,
  taskInstanceId: null,
};

const training = {
  childId,
  trainingSessionId,
  contentVersionId,
  taskInstanceId: null,
  startedAt: "2026-12-03T00:55:00Z",
  activeIntervals: [],
  endedAt: null,
  effectiveDurationMs: 0,
  status: "active",
  revision: 7,
};

const receipt: CompletionReceipt = {
  childId,
  trainingSessionId,
  contentVersionId,
  taskInstanceId: null,
  completionEventId: "923ecab5-c85e-490b-8b7c-077a2afb9c2a",
  taskStatus: null,
  rewardStatus: "unavailable",
  endedAt: "2026-12-03T01:00:02Z",
  summary: {
    effectiveDurationMs: 10_500,
    completedItemCount: 2,
    requiredItemCount: 2,
    skippedItemCount: 1,
    consecutiveTrainingDays: 3,
    completedOn: "2026-12-03",
  },
};

function reply(data: unknown, meta = { requestId, serverTime }): Response {
  return Response.json({ data, meta }, { headers: { "X-Request-ID": requestId } });
}

function childReply(child = childId): Response {
  const data = {
    childId: child,
    nickname: "测试昵称",
    timezone: "Asia/Shanghai",
    capabilities: [],
    dataOrigin: "synthetic",
  };
  const meta = {
    requestId,
    serverTime,
    sessionId,
    csrfToken,
    sessionExpiresAt: "2026-12-03T02:00:00Z",
  };
  return reply(data, meta);
}

test("完成请求断线后保留同一指令，并用重新核对的儿童会话补传", async (context) => {
  context.after(() => clearPending(scope));
  let now = 1000;
  context.mock.method(performance, "now", () => now);
  const bodies: CompletionCommand[] = [];
  let childChecks = 0;
  context.mock.method(globalThis, "fetch", async (url: string, init?: RequestInit) => {
    if (url === "/api/v1/session/child") {
      childChecks++;
      return childReply();
    }
    if (url === trainingPath) return reply(training);
    assert.equal(url, `${trainingPath}/complete`);
    assert.equal(init?.method, "POST");
    const headers = new Headers(init.headers);
    const body = JSON.parse(String(init.body)) as CompletionCommand;
    assert.equal(headers.get("X-CSRF-Token"), csrfToken);
    assert.equal(headers.get("Idempotency-Key"), body.operationId);
    bodies.push(body);
    if (bodies.length === 1) throw new TypeError("网络中断");
    return reply(receipt);
  });

  const signal = new AbortController().signal;
  await boundChild(signal);
  const snapshot = await readSession(trainingSessionId, signal);
  now = 3000;
  const command = completionCommand(snapshot);
  assert.equal(command.endedAt, "2026-12-03T01:00:02.000Z");
  assert.equal(command.expectedRevision, 7);
  assert.equal(keepPending(scope, command).saved, true);
  await assert.rejects(sendCompletion(scope, command, signal), /网络中断/);
  const pending = readPending(scope);
  assert.ok(pending?.saved);
  now = 40_000;

  assert.equal(readPending({ ...scope, childId: otherChild }), null);
  assert.deepEqual(await sendCompletion(scope, pending.command, signal), receipt);
  assert.equal(childChecks, 4);
  assert.deepEqual(bodies, [command, command]);
  const key = sessionStorage.key(0);
  assert.ok(key);
  assert.deepEqual(JSON.parse(sessionStorage.getItem(key) ?? "null"), command);
});

test("当前儿童已切换时，补传在发送写请求前停止", async (context) => {
  let attempts = 0;
  context.mock.method(globalThis, "fetch", async (url: string) => {
    if (url === "/api/v1/session/child") return childReply(otherChild);
    attempts++;
    return reply(receipt);
  });

  const command = { operationId: requestId, expectedRevision: 7, endedAt: serverTime };
  await assert.rejects(
    sendCompletion(scope, command, new AbortController().signal),
    (error: unknown) => error instanceof PracticeError && error.status === 403,
  );
  assert.equal(attempts, 0);
});

test("完成回执通过只读请求获取，明确缺少练习证据返回原错误码", async (context) => {
  let completed = false;
  let writes = 0;
  context.mock.method(globalThis, "fetch", async (url: string, init?: RequestInit) => {
    if (url === "/api/v1/session/child") return childReply();
    if (url === `${trainingPath}/completion`) {
      assert.equal(init?.method, "GET");
      return completed ? reply(receipt) : new Response(null, { status: 404 });
    }
    assert.equal(url, `${trainingPath}/complete`);
    writes++;
    return Response.json(
      {
        error: {
          code: "TRAINING_INCOMPLETE",
          message: "还有必练题需要完成。",
          fieldErrors: [],
          retryable: false,
          requestId,
        },
      },
      { status: 409 },
    );
  });

  const signal = new AbortController().signal;
  assert.equal(await readCompletion(trainingSessionId, scope, signal), null);
  const command = { operationId: requestId, expectedRevision: 7, endedAt: serverTime };
  await assert.rejects(
    sendCompletion(scope, command, signal),
    (error: unknown) => error instanceof PracticeError && error.code === "TRAINING_INCOMPLETE",
  );
  completed = true;
  assert.deepEqual(await readCompletion(trainingSessionId, scope, signal), receipt);
  assert.deepEqual(await readCompletion(trainingSessionId, scope, signal), receipt);
  assert.equal(writes, 1);
});
