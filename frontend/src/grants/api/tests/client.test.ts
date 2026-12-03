import assert from "node:assert/strict";
import { test } from "node:test";
import {
  GrantError,
  readGrant,
  readGrantContext,
  readGrantOperation,
  saveGrant,
} from "../index.ts";
import type { GrantView } from "../index.ts";
import {
  active,
  configuration,
  configured,
  contextReply,
  ids,
  metadata,
  operationReply,
  pending,
  readReply,
  response,
  saveOptions,
  target,
  writeReply,
} from "./fixtures.ts";

test("上下文按所选儿童、对象与机构查询，政策不增加内部网关封装", async (t) => {
  t.mock.method(globalThis, "fetch", async (input: RequestInfo | URL) => {
    assert.equal(
      input,
      `/api/v1/children/${ids.child}/grant-context?subjectType=person&subjectId=${ids.subject}&orgId=${ids.org}`,
    );
    return response(contextReply);
  });
  const actual = await readGrantContext(target);
  assert.equal(actual.data.policy.subject.subjectId, ids.subject);
  assert.equal(actual.data.policy.roles[1]?.role, "teacher");
  assert.equal(actual.meta.serverTime, "2026-12-01T08:00:00.234567Z");
});

test("配置与已确认上限分别返回，active不扩展原音或模型改进用途", async (t) => {
  t.mock.method(globalThis, "fetch", async () => response(readReply(pending)));
  const actual = await readGrant(target);
  assert.deepEqual(actual.data.scopes, ["report.read", "plan.read", "audio.read"]);
  assert.deepEqual(actual.data.authorization?.scopes, ["report.read", "plan.read"]);
  assert.deepEqual(actual.data.effectivePurposes, ["service"]);
  assert.equal(actual.data.needsConfirmation, true);
});

test("四种用途保留独立同意及各自政策版本", async (t) => {
  const value: GrantView = {
    ...configured,
    purposes: ["service", "recognition_adaptation", "voice_synthesis", "model_improvement"],
    purposeConsents: [
      ...configuration.purposeConsents,
      {
        purpose: "recognition_adaptation",
        consentId: ids.adaptationConsent,
        policyVersion: "adapt-v2",
      },
      { purpose: "voice_synthesis", consentId: ids.voiceConsent, policyVersion: "voice-v3" },
      { purpose: "model_improvement", consentId: ids.modelConsent, policyVersion: "model-v4" },
    ],
  };
  t.mock.method(globalThis, "fetch", async () => response(readReply(value)));
  const actual = await readGrant(target);
  assert.deepEqual(
    actual.data.purposeConsents.map((item) => item.policyVersion),
    ["service-v1", "adapt-v2", "voice-v3", "model-v4"],
  );
});

test("机构对象使用相同的强类型模型且不伪造个人成员信息", async (t) => {
  const value: GrantView = {
    ...configured,
    subjectType: "organization",
    subjectId: ids.org,
    subject: {
      ...configured.subject,
      subjectType: "organization",
      subjectId: ids.org,
      role: null,
      membershipId: null,
      membershipRevision: null,
    },
  };
  t.mock.method(globalThis, "fetch", async () => response(readReply(value)));
  const actual = await readGrant({ ...target, subjectType: "organization", subjectId: ids.org });
  assert.equal(actual.data.subject.membershipId, null);
});

const invalidGrants: readonly { readonly name: string; readonly value: unknown }[] = [
  { name: "串儿童", value: { ...configured, childId: ids.other } },
  { name: "串监护账号", value: { ...configured, guardianId: ids.other } },
  {
    name: "串机构",
    value: {
      ...configured,
      orgId: ids.other,
      subject: { ...configured.subject, orgId: ids.other },
    },
  },
  {
    name: "串协同对象",
    value: {
      ...configured,
      subjectId: ids.other,
      subject: { ...configured.subject, subjectId: ids.other },
    },
  },
  { name: "无效主体类型", value: { ...configured, subjectType: "family" } },
  { name: "重复范围", value: { ...configured, scopes: ["report.read", "report.read"] } },
  { name: "伪造角色", value: { ...configured, subject: { ...configured.subject, role: "owner" } } },
  { name: "缺少独立同意", value: { ...pending, purposeConsents: configuration.purposeConsents } },
  {
    name: "共用一个全局同意",
    value: {
      ...pending,
      purposeConsents: [
        ...configuration.purposeConsents,
        { purpose: "model_improvement", consentId: ids.consent, policyVersion: "model-v4" },
      ],
    },
  },
  { name: "有效范围超出已确认上限", value: { ...pending, effectiveScopes: ["audio.read"] } },
  {
    name: "有效用途超出已确认上限",
    value: { ...pending, effectivePurposes: ["service", "model_improvement"] },
  },
  { name: "省略新增确认", value: { ...pending, needsConfirmation: false } },
  {
    name: "已确认期限超出保存配置",
    value: { ...active, authorization: { ...configuration, expiresAt: "2028-01-01T00:00:00Z" } },
  },
  { name: "非法配置版本", value: { ...configured, revision: 0 } },
  { name: "非法授权版本", value: { ...configured, grantVersion: 2 } },
  { name: "更新时间倒退", value: { ...configured, updatedAt: "2026-12-01T06:00:00Z" } },
  { name: "不存在日期", value: { ...configured, expiresAt: "2027-02-30T00:00:00Z" } },
  { name: "缺少时区", value: { ...configured, expiresAt: "2027-01-01T00:00:00" } },
  { name: "额外敏感正文", value: { ...configured, transcript: "不应返回的正文" } },
];

for (const invalid of invalidGrants) {
  test(`拒绝无法核对的授权：${invalid.name}`, async (t) => {
    t.mock.method(globalThis, "fetch", async () =>
      response({ ...readReply(), data: invalid.value }),
    );
    await assert.rejects(
      readGrant(target),
      (error: unknown) => error instanceof GrantError && error.kind === "contract",
    );
  });
}

test("最低已见版本阻止当前读取回退，不用于历史操作", async (t) => {
  t.mock.method(globalThis, "fetch", async () => response(readReply()));
  await assert.rejects(
    readGrant({ ...target, minimumRevision: 2 }),
    (error: unknown) => error instanceof GrantError && error.kind === "contract",
  );
});

test("PUT使用原UUID提交键和调用方会话验证信息，默认不确认计划写入", async (t) => {
  t.mock.method(globalThis, "fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    assert.equal(input, `/api/v1/children/${ids.child}/grants/${ids.subject}`);
    assert.equal(init?.method, "PUT");
    assert.equal(init?.credentials, "same-origin");
    assert.equal(init?.cache, "no-store");
    const headers = new Headers(init?.headers);
    assert.equal(headers.get("Idempotency-Key"), ids.operation);
    assert.equal(headers.get("X-CSRF-Token"), "test-only-session-csrf");
    assert.equal(init?.body, JSON.stringify({ ...saveOptions.body, confirmPlanWrite: false }));
    return response(writeReply());
  });
  const actual = await saveGrant(saveOptions);
  assert.equal(actual.meta.operationId, ids.operation);
  assert.equal(actual.data.revision, 1);
  assert.equal(actual.data.status, "configured");
});

test("保存新增配置可以保留旧生效上限，不要求回执状态等于configured", async (t) => {
  t.mock.method(globalThis, "fetch", async () => response(writeReply(pending)));
  const actual = await saveGrant({
    ...saveOptions,
    body: {
      ...saveOptions.body,
      scopes: pending.scopes,
      purposes: pending.purposes,
      expiresAt: pending.expiresAt,
      expectedRevision: 2,
    },
  });
  assert.equal(actual.data.status, "active");
  assert.equal(actual.data.needsConfirmation, true);
  assert.deepEqual(actual.data.authorization?.purposes, ["service"]);
});

test("相邻确认必须对应保存配置并返回相邻版本", async (t) => {
  t.mock.method(globalThis, "fetch", async () => response(writeReply(active)));
  const actual = await saveGrant({
    ...saveOptions,
    body: {
      ...saveOptions.body,
      status: "active",
      expectedRevision: 1,
    },
  });
  assert.equal(actual.data.revision, 2);
  assert.equal(actual.data.needsConfirmation, false);
});

test("启用评估任务权限时需要独立确认", async (t) => {
  const scopes = ["assessment.write"] as const;
  const body = {
    ...saveOptions.body,
    scopes,
    status: "active",
    expectedRevision: 1,
    confirmPlanWrite: true,
  } as const;
  const fetch = t.mock.method(
    globalThis,
    "fetch",
    async (_input: RequestInfo | URL, init?: RequestInit) => {
      assert.equal(init?.body, JSON.stringify({ ...body, confirmAssessmentWrite: true }));
      return response(
        writeReply({
          ...active,
          scopes,
          authorization: { ...configuration, scopes },
          effectiveScopes: scopes,
        }),
      );
    },
  );
  await assert.rejects(
    saveGrant({ ...saveOptions, body }),
    (error: unknown) =>
      error instanceof GrantError && error.kind === "input" && error.message.includes("评估任务"),
  );
  assert.equal(fetch.mock.callCount(), 0);
  const actual = await saveGrant({
    ...saveOptions,
    body: { ...body, confirmAssessmentWrite: true },
  });
  assert.deepEqual(actual.data.effectiveScopes, scopes);
});

test("原操作恢复保持历史事实，再读取当前授权可以得到不同状态", async (t) => {
  const revoked: GrantView = {
    ...active,
    authorization: null,
    status: "revoked",
    effectiveStatus: "revoked",
    effectiveScopes: [],
    effectivePurposes: [],
    needsConfirmation: false,
    revision: 3,
    grantVersion: 3,
  };
  t.mock.method(globalThis, "fetch", async (input: RequestInfo | URL) =>
    String(input).includes("grant-operations")
      ? response(operationReply(active))
      : response(readReply(revoked)),
  );
  const history = await readGrantOperation({
    ...target,
    operationId: ids.operation,
    expectedRevision: 1,
  });
  const current = await readGrant(target);
  assert.equal(history.data.result.status, "active");
  assert.equal(current.data.status, "revoked");
  assert.equal(history.meta.operationId, null);
});

test("未确认写入的操作查询同UUID也必须绑定原对象", async (t) => {
  t.mock.method(globalThis, "fetch", async () => response(operationReply()));
  await assert.rejects(
    readGrantOperation({ ...target, subjectId: ids.other, operationId: ids.operation }),
    (error: unknown) => error instanceof GrantError && error.kind === "contract",
  );
});

test("不接受Web上下文外层出现内部网关binding", async (t) => {
  t.mock.method(globalThis, "fetch", async () =>
    response({
      data: {
        binding: { childId: ids.child },
        policy: contextReply.data.policy,
        currentGrant: null,
      },
      meta: metadata,
    }),
  );
  await assert.rejects(
    readGrantContext(target),
    (error: unknown) => error instanceof GrantError && error.kind === "contract",
  );
});
