import assert from "node:assert/strict";
import { test } from "node:test";
import { setImmediate } from "node:timers/promises";
import "../../grants/controller/test-loader.ts";
import type { ReportVersion } from "../../professional-reports/contracts.ts";
import "./exports.test.ts";

const { TrendsError } = await import("../../parent-trends/api.ts");
const { readReports, readReportVersion } = await import("../../professional-reports/api.ts");
const { readSelection } = await import("../routes.ts");
const { canExportReport } = await import("../scope.ts");
const { readReportTrends } = await import("../trends.ts");
const { ReportSubmission } = await import("../workflow.ts");

const id = (number: number) => `10000000-0000-4000-8000-${String(number).padStart(12, "0")}`;
const timestamp = "2026-12-03T03:00:00Z";
const period = { start: "2026-12-03", end: "2026-12-03", tz: "Asia/Shanghai" };
const signed = {
  orgId: id(1),
  childId: id(2),
  reportId: id(3),
  reportVersionId: id(4),
  assessmentId: id(5),
  version: 1,
  revision: 5,
  status: "signed",
  conclusion: "继续记录开口表达的次数。",
  period,
  scores: [
    {
      key: "assessmentScore",
      value: 2.5,
      unit: "score",
      sampleCount: 2,
      period: { start: period.start, end: period.end, timezone: period.tz },
      calculationVersion: "test-scale-v2",
      updatedAt: timestamp,
      numerator: 5,
      denominator: 2,
    },
  ],
  scoreSource: {
    scaleId: id(6),
    scaleVersionId: id(7),
    scaleTitle: "测试量表",
    version: 2,
    reviewRef: id(8),
    completedAt: timestamp,
    method: "mean",
    numerator: 5,
    denominator: 2,
    sampleCount: 2,
  },
  authorId: id(9),
  submittedBy: id(9),
  reviewedBy: id(10),
  reviewedAt: timestamp,
  signedBy: id(11),
  signedAt: timestamp,
  returnReason: null,
  snapshotHash: "67".repeat(32),
  notificationEventId: id(12),
  updatedAt: timestamp,
  actions: [],
} as const satisfies ReportVersion;

function reply(data: unknown, nextCursor: string | null = null, operationId?: string): Response {
  const requestId = id(13);
  return Response.json(
    {
      data,
      meta: {
        requestId,
        serverTime: timestamp,
        nextCursor,
        hasMore: nextCursor !== null,
        operationId,
      },
    },
    { headers: { "X-Request-ID": requestId } },
  );
}

test("按儿童和周期分页读取签发报告，监护请求不发送机构头", async (t) => {
  const signal = new AbortController().signal;
  const fetch = t.mock.method(globalThis, "fetch", async (path: string, request: RequestInit) => {
    assert.equal(new Headers(request.headers).has("X-Organization-ID"), false);
    assert.equal(request.credentials, "same-origin");
    const url = new URL(path, "https://test.invalid");
    assert.equal(url.pathname, `/api/v1/children/${signed.childId}/reports`);
    assert.deepEqual(Object.fromEntries(url.searchParams), {
      start: "2026-12-01",
      end: "2026-12-07",
      status: "signed",
      limit: "1",
      ...(fetch.mock.callCount() === 0 ? {} : { cursor: "下一页/+" }),
    });
    return fetch.mock.callCount() === 0 ? reply([signed], "下一页/+") : reply([]);
  });
  const options = {
    signal,
    start: "2026-12-01",
    end: "2026-12-07",
    status: "signed",
    limit: 1,
  } as const;
  const first = await readReports(signed.childId, options);
  assert.deepEqual(first, { reports: [signed], nextCursor: "下一页/+" });
  const second = await readReports(signed.childId, { ...options, cursor: first.nextCursor });
  assert.deepEqual(second, { reports: [], nextCursor: null });
});

test("精确读已签发版本时核对儿童、版本和机构，拒绝可编辑或泄漏原音的投影", async (t) => {
  const signal = new AbortController().signal;
  let response: unknown = signed;
  const fetch = t.mock.method(globalThis, "fetch", async (url: string, request: RequestInit) => {
    assert.equal(url, `/api/v1/report-versions/${signed.reportVersionId}`);
    assert.equal(new Headers(request.headers).get("X-Organization-ID"), signed.orgId);
    return reply(response);
  });
  const options = { signal, orgId: signed.orgId, childId: signed.childId, signedOnly: true };
  assert.deepEqual(await readReportVersion(signed.reportVersionId, options), signed);
  for (const wrong of [
    { childId: id(99) },
    { orgId: id(99) },
    { reportVersionId: id(99) },
    { status: "draft", conclusion: null },
    { actions: ["edit"] },
    { recordingUrl: "/private/recording.wav" },
    { scores: [{ ...signed.scores[0], rawText: "测试作答" }] },
  ]) {
    response = { ...signed, ...wrong };
    await assert.rejects(readReportVersion(signed.reportVersionId, options), /不一致/);
  }
  assert.equal(fetch.mock.callCount(), 8);
});

test("报告读取兼容旧分数并校验能力分项的计分与来源", async (t) => {
  const [total] = signed.scores;
  const version = `assessment-capability-score/v1/${signed.scoreSource.scaleVersionId}`;
  const pronunciation = {
    ...total,
    key: "pronunciationClarity",
    method: "sum",
    value: -3,
    numerator: -3,
    denominator: 1,
    calculationVersion: `${version}/pronunciationClarity/sum`,
  } as const;
  const word = {
    ...total,
    key: "wordExpression",
    method: "mean",
    value: 1.5,
    numerator: 3,
    calculationVersion: `${version}/wordExpression/mean`,
  } as const;
  const sentence = {
    ...word,
    key: "sentenceExpression",
    value: 1,
    numerator: 2,
    calculationVersion: `${version}/sentenceExpression/mean`,
  } as const;
  const valid = [
    signed,
    { ...signed, scores: [] },
    { ...signed, scores: [total, word] },
    { ...signed, scores: [total, pronunciation, word, sentence] },
  ] as const satisfies readonly ReportVersion[];
  let response: unknown = signed;
  t.mock.method(globalThis, "fetch", async () => reply(response));
  const options = { childId: signed.childId, signal: new AbortController().signal };
  const read = () => readReportVersion(signed.reportVersionId, options);

  for (const report of valid) {
    response = report;
    assert.deepEqual(await read(), report);
  }

  const wrongSource = `assessment-capability-score/v1/${id(99)}/wordExpression/mean`;
  const invalid = [
    ["分项在总分之前", [word, total]],
    ["总分包含分项计分方式", [{ ...total, method: "mean" }]],
    ["分项重复", [total, word, word]],
    ["计分方式缺失", [total, { ...word, method: undefined }]],
    ["计分方式错误", [total, { ...word, method: "max" }]],
    ["求和分母错误", [total, { ...pronunciation, numerator: -6, denominator: 2 }]],
    ["平均分母错误", [total, { ...word, value: 3, denominator: 1 }]],
    ["分数与分子分母不符", [total, { ...word, value: 2 }]],
    ["计分版本使用其他量表版本", [total, { ...word, calculationVersion: wrongSource }]],
    ["日期窗口与总分不一致", [total, { ...word, period: { ...word.period, end: "2026-12-04" } }]],
    ["时区与总分不一致", [total, { ...word, period: { ...word.period, timezone: "UTC" } }]],
    ["更新时间与总分不一致", [total, { ...word, updatedAt: "2026-12-03T04:00:00Z" }]],
  ] as const;
  for (const [reason, scores] of invalid) {
    response = { ...signed, scores };
    await assert.rejects(read, /不一致/, reason);
  }
});

test("取消儿童上下文后不接收迟到的报告结果", async (t) => {
  const controller = new AbortController();
  const fetch = t.mock.method(globalThis, "fetch", async (_url: string, request: RequestInit) => {
    assert.equal(request.signal?.aborted, false);
    await setImmediate();
    return reply([signed]);
  });
  const read = readReports(signed.childId, { signal: controller.signal });
  controller.abort();
  await assert.rejects(read, { name: "AbortError" });
  assert.equal(fetch.mock.callCount(), 1);
});

const membership = {
  membershipId: id(14),
  userId: id(11),
  orgId: signed.orgId,
  role: "therapist",
  actions: ["report.read", "assessment.write"],
  resources: [signed.childId],
  status: "active",
  expiresAt: "2026-12-04T03:00:00Z",
  revision: 1,
} as const;
const child = {
  childId: signed.childId,
  nickname: "测试儿童",
  ageYears: 7,
  scopes: membership.actions,
};
const identity = {
  data: {
    userId: membership.userId,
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
    requestId: id(13),
    serverTime: timestamp,
    sessionId: id(15),
    sessionExpiresAt: membership.expiresAt,
    csrfToken: "test-csrf",
  },
} as const;
const scope = { orgId: signed.orgId, childId: signed.childId };

test("机构报告导出允许康复师申请，拒绝教师和协同人员", () => {
  const signal = new AbortController().signal;
  const viewing = { identity, scope, child, signedOnly: true, signal };
  assert.equal(canExportReport(viewing), true);
  for (const role of ["teacher", "collaborator"] as const) {
    const data = { ...identity.data, roles: [role], memberships: [{ ...membership, role }] };
    assert.equal(canExportReport({ ...viewing, identity: { ...identity, data } }), false);
  }
});

function authorization(url: string, permitted = true): Response | null {
  if (url === "/api/v1/me") return Response.json(identity);
  if (url === `/api/v1/children/${scope.childId}`)
    return reply({ ...child, scopes: permitted ? child.scopes : ["report.read"] });
  return null;
}

const approved = {
  ...signed,
  signedAt: null,
  signedBy: null,
  status: "approved",
  revision: 4,
  notificationEventId: null,
  actions: ["sign"],
} as const satisfies ReportVersion;

function trendReply(report: ReportVersion, start: string): Response {
  const window = { start, end: report.period.end, timezone: report.period.tz };
  const comparison = ["pronunciationClarity", "expressionAbility"].map((key) => ({
    key,
    current: {
      key,
      period: window,
      value: null,
      unit: "score",
      reason: "ASSESSMENT_UNAVAILABLE",
      sampleCount: 0,
      updatedAt: timestamp,
      calculationVersion: null,
      numerator: null,
      denominator: null,
    },
    baseline: null,
    delta: null,
    deltaUnit: null,
    growthPercent: null,
    reason: "CURRENT_UNAVAILABLE",
  }));
  return reply({
    childId: report.childId,
    reportVersionId: report.reportVersionId,
    today: "2026-12-04",
    period: window,
    granularity: "week",
    comparison,
    series: [],
    updatedAt: timestamp,
  });
}

test("教师和协同人员读取趋势后重验会话及同一签发报告", async (t) => {
  const signal = new AbortController().signal;
  const reader = (role: "teacher" | "collaborator") => ({
    ...identity,
    data: {
      ...identity.data,
      roles: [role],
      memberships: [{ ...membership, role, actions: ["report.read"] }],
    },
  });
  let current = reader("teacher");
  let reportStatus = 200;
  let trendStatus = 200;
  t.mock.method(globalThis, "fetch", async (path: string, request: RequestInit) => {
    if (path === "/api/v1/me") return Response.json(current);
    assert.equal(new Headers(request.headers).get("X-Organization-ID"), signed.orgId);
    if (path === `/api/v1/report-versions/${signed.reportVersionId}`)
      return reportStatus === 200 ? reply(signed) : new Response(null, { status: reportStatus });
    const url = new URL(path, "https://test.invalid");
    assert.equal(url.pathname, `/api/v1/children/${signed.childId}/trends`);
    assert.equal(url.searchParams.get("reportVersionId"), signed.reportVersionId);
    assert.equal(url.searchParams.get("start"), "2026-11-04");
    assert.equal(url.searchParams.get("end"), "2026-12-03");
    return trendStatus === 200
      ? trendReply(signed, "2026-11-04")
      : new Response(null, {
          status: trendStatus,
        });
  });
  const viewing = (actor: ReturnType<typeof reader>) => ({
    identity: actor,
    scope,
    child: { ...child, scopes: ["report.read"] },
    signedOnly: true,
    signal,
  });
  for (const role of ["teacher", "collaborator"] as const) {
    current = reader(role);
    assert.deepEqual((await readReportTrends(viewing(current), signed, "30d", signal)).series, []);
  }

  const context = viewing(current);
  reportStatus = 403;
  await assert.rejects(readReportTrends(context, signed, "30d", signal), {
    name: "PlanError",
    status: 403,
  });
  trendStatus = 403;
  await assert.rejects(readReportTrends(context, signed, "30d", signal), { name: "PlanError" });
  reportStatus = 200;
  for (const status of [403, 503]) {
    trendStatus = status;
    await assert.rejects(
      readReportTrends(context, signed, "30d", signal),
      (error) => error instanceof TrendsError && error.status === status,
    );
  }
  trendStatus = 200;
  current = { ...current, meta: { ...current.meta, sessionId: id(99) } };
  await assert.rejects(readReportTrends(context, signed, "30d", signal), { status: 401 });
});

test("切换报告时丢弃迟到的签发版趋势，可查询当前工作版的近三个月", async (t) => {
  const working = { ...approved, reportVersionId: id(16), version: 2 };
  const previous = new AbortController();
  const active = new AbortController().signal;
  let release: (response: Response) => void = () => {};
  const late = new Promise<Response>((resolve) => {
    release = resolve;
  });
  t.mock.method(globalThis, "fetch", async (path: string, request: RequestInit) => {
    if (path === "/api/v1/me") return Response.json(identity);
    if (path === `/api/v1/report-versions/${working.reportVersionId}`) return reply(working);
    const url = new URL(path, "https://test.invalid");
    assert.equal(url.pathname, `/api/v1/children/${signed.childId}/trends`);
    if (url.searchParams.get("reportVersionId") === signed.reportVersionId) {
      const response = await late;
      assert.equal(request.signal?.aborted, true);
      return response;
    }
    assert.equal(url.searchParams.get("reportVersionId"), working.reportVersionId);
    assert.equal(url.searchParams.get("start"), "2026-09-04");
    assert.equal(url.searchParams.get("end"), "2026-12-03");
    assert.equal(url.searchParams.get("granularity"), "week");
    return trendReply(working, "2026-09-04");
  });
  const context = { scope, identity, child, signedOnly: false, signal: active };
  const discarded = assert.rejects(readReportTrends(context, signed, "30d", previous.signal), {
    name: "AbortError",
  });
  previous.abort();
  const data = await readReportTrends(context, working, "3m", active);
  release(trendReply(signed, "2026-11-04"));
  await discarded;
  assert.equal(data.reportVersionId, working.reportVersionId);
});

test("打开精确版本时，只有当前草稿的相同修订可以提供复核或签发动作", async (t) => {
  const signal = new AbortController().signal;
  const exact = { ...approved, actions: [] };
  let current: ReportVersion = approved;
  t.mock.method(globalThis, "fetch", async (url: string) => {
    if (url === `/api/v1/report-versions/${approved.reportVersionId}`) return reply(exact);
    assert.equal(url, `/api/v1/reports/${approved.reportId}/draft`);
    return reply(current);
  });
  const context = { scope, identity, child, signedOnly: false, signal };
  const address = { reportVersionId: approved.reportVersionId };
  assert.deepEqual(await readSelection(context, address), approved);
  current = signed;
  assert.deepEqual(await readSelection(context, address), exact);
});

test("签发响应丢失后复用原版本、修订和操作编号，签发后精确核对同一快照", async (t) => {
  const signal = new AbortController().signal;
  const versionPath = `/api/v1/report-versions/${signed.reportVersionId}`;
  const operations: string[] = [];
  let current: ReportVersion = { ...approved, actions: [] };
  let exactReads = 0;
  t.mock.method(globalThis, "fetch", async (url: string, request: RequestInit) => {
    const allowed = authorization(url);
    if (allowed) return allowed;
    const headers = new Headers(request.headers);
    assert.equal(headers.get("X-Organization-ID"), signed.orgId);
    if (url === `/api/v1/reports/${signed.reportId}/draft`) return reply(approved);
    if (url === versionPath) {
      exactReads += 1;
      return reply(current);
    }
    assert.equal(url, `/api/v1/reports/${signed.reportId}/sign`);
    assert.equal(request.method, "POST");
    assert.equal(headers.get("X-CSRF-Token"), identity.meta.csrfToken);
    assert.deepEqual(JSON.parse(String(request.body)), {
      version: 1,
      expectedRevision: 4,
      snapshotHash: signed.snapshotHash,
    });
    const operationId = headers.get("Idempotency-Key") ?? "";
    assert.match(operationId, /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/);
    operations.push(operationId);
    if (operations.length === 1) {
      current = signed;
      throw new Error("签发响应丢失");
    }
    return reply(signed, null, operationId);
  });
  const submit = new ReportSubmission(
    { scope, identity, child, signedOnly: false, signal },
    approved,
    { action: "sign" },
  );
  await assert.rejects(submit.send(), /无法连接/);
  assert.deepEqual(await submit.send(), signed);
  assert.equal(operations.length, 2);
  assert.equal(operations[0], operations[1]);
  assert.equal(exactReads, 2);
});

test("新版草稿出现后拒绝覆盖已选修订，当前儿童失权时不提交修改", async (t) => {
  const signal = new AbortController().signal;
  const old = { ...signed, actions: ["edit"] } as const satisfies ReportVersion;
  const latest = {
    ...old,
    reportVersionId: id(16),
    version: 2,
    revision: 5,
    status: "draft",
    conclusion: "另一会话已经保存",
  } as const satisfies ReportVersion;
  let permitted = true;
  const fetch = t.mock.method(globalThis, "fetch", async (url: string, request: RequestInit) => {
    const allowed = authorization(url, permitted);
    if (allowed) return allowed;
    assert.equal(url, `/api/v1/reports/${signed.reportId}/draft`);
    assert.equal(request.method, undefined);
    return reply(latest);
  });
  const submit = new ReportSubmission({ scope, identity, child, signedOnly: false, signal }, old, {
    action: "edit",
    conclusion: "我填写的结论",
  });
  await assert.rejects(submit.send(), /版本或可用操作已变化/);
  permitted = false;
  await assert.rejects(submit.send(), /权限已失效/);
  assert.equal(fetch.mock.callCount(), 5);
});
