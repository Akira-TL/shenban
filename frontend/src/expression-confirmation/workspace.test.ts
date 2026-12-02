import assert from "node:assert/strict";
import { test } from "node:test";
import type { IdentityResponse } from "../account/contracts.ts";
import type { Draft } from "../state.ts";
import { ConfirmationError, ConfirmationWorkspace } from "./workspace.ts";

const ids = {
  child: "3bb8cd1b-63e0-4f63-9e53-0ed9d79fc882",
  user: "1be72c10-ed39-48a5-8b7b-ac945ad83cfa",
  scene: "f2e2eb00-13d5-42ab-a5f1-561bee6ffd21",
  account: "ee6898f5-e2e9-48de-802b-a1406a10c394",
  expression: "8e25b3d0-4457-406c-bd87-be9992588670",
  record: "8c5a0d5e-dcc9-404d-9733-c44a5c21801b",
  request: "e1690e45-e3af-4423-bec3-ca37ab6b958f",
};
const at = "2026-12-02T09:20:00Z";
const identity: IdentityResponse = {
  data: {
    userId: ids.user,
    identityProvider: "test",
    identitySubject: ids.user,
    displayName: "合成测试身份",
    status: "active",
    verifiedAt: null,
    roles: ["child"],
    memberships: [],
    guardianChildIds: [],
    capabilities: [],
  },
  meta: {
    requestId: ids.request,
    serverTime: at,
    sessionId: ids.account,
    sessionExpiresAt: "2026-12-02T10:20:00Z",
    csrfToken: "test-only-csrf-token",
  },
};
const draft: Draft = {
  screen: "review",
  source: "recognition",
  text: "我想喝水。",
  sceneId: ids.scene,
  expressionSessionId: ids.expression,
  expressionRevision: 3,
};

test("识别来源的确认回执若已被更新版本取代，仍显示待核对状态", async (context) => {
  const calls: string[] = [];
  const reply = (data: object, revision: number, operationId: string | null) =>
    Response.json(
      {
        data,
        meta: {
          requestId: ids.request,
          serverTime: at,
          revision,
          operationId,
          nextCursor: null,
          hasMore: false,
        },
      },
      { headers: { "X-Request-ID": ids.request } },
    );
  context.mock.method(
    globalThis,
    "fetch",
    async (input: string | URL | Request, init?: RequestInit) => {
      const path = String(input);
      calls.push(path);
      if (path === "/api/v1/me") return Response.json(identity);
      if (path.endsWith("/confirm")) {
        assert.deepEqual(JSON.parse(String(init?.body)), {
          confirmedText: draft.text,
          expectedRevision: 3,
        });
        return reply(
          { confirmedRevision: 4, recordId: ids.record, textHash: "a".repeat(64) },
          4,
          new Headers(init?.headers).get("Idempotency-Key"),
        );
      }
      assert.match(path, /\/children\/[^/]+\/expression-sessions\//);
      return reply(
        {
          sessionId: ids.expression,
          childId: ids.child,
          sceneId: ids.scene,
          createdBy: ids.user,
          source: "audio",
          sourceText: null,
          status: "confirmed",
          revision: 5,
          confirmedRevision: 5,
          confirmedText: "现在想先休息。",
        },
        5,
        null,
      );
    },
  );
  await assert.rejects(
    new ConfirmationWorkspace().submit(
      draft,
      draft.text,
      { childId: ids.child, sessionId: ids.account },
      new AbortController().signal,
    ),
    (error: unknown) => error instanceof ConfirmationError && error.conflict,
  );
  assert.equal(calls.filter((path) => path.endsWith("/confirm")).length, 1);
  assert.equal(calls.filter((path) => path.endsWith("/me")).length, 2);
});
