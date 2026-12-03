import assert from "node:assert/strict";
import { test } from "node:test";
import { setImmediate } from "node:timers/promises";
import "../src/grants/controller/test-loader.ts";
import { notificationTarget } from "../src/parent-messages/notification-target.ts";
import {
  checkObservation,
  normalizeObservation,
  observationLength,
  prepareObservation,
  reportsPath,
  selectedWeek,
  type FamilyObservation,
} from "../src/parent-reports/contracts.ts";
import {
  reportReturn,
  reportVersionPath,
  requestedReportVersion,
} from "../src/parent-reports/navigation.ts";
import type { ReportVersion } from "../src/professional-reports/api.ts";

const { listObservations, ObservationError, readObservation, writeObservation } =
  await import("../src/parent-reports/api.ts");

const childId = "42000000-0000-4000-8000-000000000001";
const otherChild = "42000000-0000-4000-8000-000000000002";
const authorId = "42000000-0000-4000-8000-000000000003";
const observationId = "42000000-0000-4000-8000-000000000004";
const requestId = "42000000-0000-4000-8000-000000000005";
const today = "2026-12-03";
const timezone = "Asia/Shanghai";
const listingPath = `/api/v1/children/${childId}/observations`;
const detailPath = `${listingPath}/${observationId}`;
const meta = { requestId, serverTime: "2026-12-03T03:00:00Z" };
const period = { start: "2026-11-23", end: "2026-11-29", timezone };
const observation: FamilyObservation = {
  childId,
  authorId,
  observationId,
  date: "2026-11-29",
  text: "一起读绘本。",
  revision: 2,
};

test("规范化和去空白后的长度按 Unicode 码点及家庭日期判断", () => {
  const input = { date: today, text: `\u0085 e\u0301${"𠮷".repeat(1999)}\u3000` };
  assert.equal(normalizeObservation(input.text), `é${"𠮷".repeat(1999)}`);
  assert.equal(observationLength(input.text), 2000);
  assert.equal(checkObservation(input, today).text, undefined);
  assert.ok(checkObservation({ ...input, text: input.text.trim() + "𠮷" }, today).text);
  assert.ok(checkObservation({ ...input, text: "\u0085\t　" }, today).text);
  assert.ok(checkObservation({ ...input, text: "观察\0" }, today).text);
  assert.ok(checkObservation({ ...input, date: "2026-02-29" }, today).date);
  assert.ok(checkObservation({ ...input, date: "2026-12-04" }, today).date);
  assert.equal(checkObservation(input, today).date, undefined);
});

test("预填周期及来源保留同一儿童的 H03、H04 查询条件", () => {
  assert.equal(selectedWeek(`?childId=${childId}`), "current");
  assert.equal(selectedWeek(`?childId=${childId}&week=previous`), "previous");
  assert.equal(selectedWeek("?week=previous&week=current"), "current");
  assert.equal(
    reportsPath(childId, "previous"),
    `/parent/reports?childId=${childId}&week=previous`,
  );
  const origin = "https://shenban.example";
  const query = `childId=${childId}&start=2026-11-01&end=2026-11-30`;
  for (const page of ["/parent/analysis", "/parent/trends"]) {
    const source = `${origin}${page}?${query}`;
    assert.equal(reportReturn(source, origin, childId).href, `${page}?${query}`);
    assert.equal(reportReturn(source, origin, otherChild).href, `${page}?childId=${otherChild}`);
    assert.equal(
      reportReturn(`${source}&start=2026-10-10`, origin, childId).href,
      `${page}?childId=${childId}`,
    );
  }
  for (const source of [
    "",
    `${origin}/parent`,
    `https://elsewhere.example/parent/trends?${query}`,
  ]) {
    assert.equal(reportReturn(source, origin, childId).href, `/parent?childId=${childId}`);
  }
});

test("报告通知保留签发版本标识，计划通知仍打开发布快照", () => {
  const reportVersionId = "42000000-0000-4000-8000-000000000006";
  const notice = {
    eventType: "report.signed",
    childId,
    resourceId: reportVersionId,
    resourceVersion: 2,
  };
  const path = `/parent/reports?childId=${childId}&reportVersionId=${reportVersionId}`;
  const origin = "https://shenban.example";
  assert.equal(notificationTarget(notice)?.href, path);
  assert.equal(notificationTarget(notice)?.label, "查看报告");
  assert.equal(
    notificationTarget({ ...notice, eventType: "plan.published" })?.href,
    `/parent/training?childId=${childId}&planVersionId=${reportVersionId}`,
  );
  assert.equal(notificationTarget({ ...notice, eventType: "grant.revoked" }), null);
  assert.equal(notificationTarget({ ...notice, childId: null }), null);
  assert.equal(notificationTarget({ ...notice, resourceVersion: null }), null);
  assert.equal(requestedReportVersion(new URL(path, origin).search), reportVersionId);
  assert.equal(
    requestedReportVersion(`?reportVersionId=${reportVersionId}&reportVersionId=`),
    undefined,
  );
  assert.equal(requestedReportVersion("?reportVersionId="), undefined);
  assert.equal(
    reportVersionPath(null, reportVersionId),
    `/parent/reports?reportVersionId=${reportVersionId}`,
  );
  assert.equal(reportReturn(`${origin}/parent/messages`, origin, childId).href, "/parent/messages");
  const weekly = `/parent/reports?childId=${childId}&week=previous`;
  assert.equal(reportReturn(`${origin}${weekly}`, origin, childId).href, weekly);
});

test("按家庭周请求稳定游标，拒绝混入其他儿童的观察", async (t) => {
  const mock = t.mock.method(globalThis, "fetch", async (path: string, init: RequestInit) => {
    assert.equal(path, `${listingPath}?week=previous&limit=20&cursor=week%2Bpage`);
    assert.equal(init?.cache, "no-store");
    return Response.json({
      data: [observation],
      meta: { ...meta, today, timezone, period, hasMore: false, nextCursor: null },
    });
  });
  const signal = new AbortController().signal;
  assert.deepEqual(await listObservations(childId, "previous", "week+page", signal), {
    records: [observation],
    today,
    period,
    nextCursor: null,
  });
  mock.mock.mockImplementationOnce(async () =>
    Response.json({
      data: [{ ...observation, childId: otherChild }],
      meta: { ...meta, today, timezone, period, hasMore: false, nextCursor: null },
    }),
  );
  await assert.rejects(listObservations(childId, "previous", null, signal), ObservationError);
});

test("创建结果未知时用原 UUID 和相同规范化载荷读取同一回执", async (t) => {
  const input = { date: today, text: " e\u0301，练习读书。　" };
  const operation = prepareObservation(input, null, null);
  const signal = new AbortController().signal;
  const saved = { ...observation, date: today, text: "é，练习读书。", revision: 1 };
  let count = 0;
  const fetch = t.mock.method(globalThis, "fetch", async (path: string, init: RequestInit) => {
    assert.equal(path, listingPath);
    assert.equal(init?.method, "POST");
    const headers = new Headers(init?.headers);
    assert.equal(headers.get("X-CSRF-Token"), "csrf-token");
    assert.equal(headers.get("Idempotency-Key"), operation.key);
    assert.deepEqual(JSON.parse(String(init?.body)), { date: today, text: saved.text });
    if (++count === 1) throw new TypeError("断开连接");
    return Response.json(
      { data: saved, meta: { ...meta, operationId: operation.key, revision: 1 } },
      { status: 201 },
    );
  });
  await assert.rejects(
    writeObservation(childId, operation, "csrf-token", signal),
    ObservationError,
  );
  const retry = prepareObservation({ ...input, text: saved.text }, null, operation);
  assert.equal(retry.key, operation.key);
  assert.deepEqual(await writeObservation(childId, retry, "csrf-token", signal), saved);
  assert.equal(fetch.mock.callCount(), 2);
});

test("版本冲突读取已移周的当前修订，确认后使用新版本和新键", async (t) => {
  const draft = { date: today, text: "保留的观察草稿。" };
  const operation = prepareObservation(draft, { observationId, expectedRevision: 1 }, null);
  const signal = new AbortController().signal;
  const fetch = t.mock.method(globalThis, "fetch", async (path: string, init: RequestInit) => {
    assert.equal(path, detailPath);
    if (!init?.method) return Response.json({ data: observation, meta: { ...meta, revision: 2 } });
    assert.equal(init.method, "PATCH");
    assert.deepEqual(JSON.parse(String(init.body)), { ...draft, expectedRevision: 1 });
    return Response.json(
      {
        error: {
          code: "REVISION_CONFLICT",
          message: "当前版本已变化",
          fieldErrors: [],
          retryable: false,
          requestId,
          currentRevision: 2,
        },
      },
      { status: 409 },
    );
  });
  await assert.rejects(
    writeObservation(childId, operation, "csrf-token", signal),
    (error: unknown) =>
      error instanceof ObservationError &&
      error.status === 409 &&
      error.code === "REVISION_CONFLICT" &&
      error.currentRevision === 2,
  );
  const latest = await readObservation(childId, observationId, signal);
  assert.deepEqual(latest, observation);
  const confirmed = prepareObservation(
    draft,
    { observationId, expectedRevision: latest.revision },
    operation,
  );
  assert.notEqual(confirmed.key, operation.key);
  const saved = { ...observation, ...draft, revision: 3 };
  fetch.mock.mockImplementationOnce(async (path: string, init: RequestInit) => {
    assert.equal(path, detailPath);
    assert.equal(new Headers(init?.headers).get("Idempotency-Key"), confirmed.key);
    assert.deepEqual(JSON.parse(String(init?.body)), { ...draft, expectedRevision: 2 });
    return Response.json({
      data: saved,
      meta: { ...meta, operationId: confirmed.key, revision: 3 },
    });
  });
  assert.deepEqual(await writeObservation(childId, confirmed, "csrf-token", signal), saved);
});

test("周报告翻页和精确读取只显示当前儿童的签发快照", async (t) => {
  class Control extends EventTarget {
    readonly dataset: { reportVersionId?: string } = {};
    readonly children: Control[] = [];
    hidden = false;
    textContent = "";
    setAttribute(): void {}
    removeAttribute(): void {}
    focus(): void {}
    append(...nodes: (Control | string)[]): void {
      for (const node of nodes) if (node instanceof Control) this.children.push(node);
    }
    replaceChildren(): void {
      this.children.length = 0;
    }
  }
  const controls = new Map<string, Control>();
  function control(name: string): Control {
    const element = controls.get(name) ?? new Control();
    controls.set(name, element);
    return element;
  }
  const globals = {
    document: { getElementById: control, createElement: () => new Control() },
    HTMLElement: Control,
    HTMLHeadingElement: Control,
    HTMLParagraphElement: Control,
    HTMLUListElement: Control,
    HTMLButtonElement: Control,
  };
  for (const [name, value] of Object.entries(globals)) {
    const original = Object.getOwnPropertyDescriptor(globalThis, name);
    Object.defineProperty(globalThis, name, { value, configurable: true });
    t.after(() => {
      if (original) Object.defineProperty(globalThis, name, original);
      else Reflect.deleteProperty(globalThis, name);
    });
  }

  const reportVersionId = "42000000-0000-4000-8000-000000000006";
  const laterVersionId = "42000000-0000-4000-8000-000000000007";
  const numbers = { numerator: 0, denominator: 1, sampleCount: 1 };
  const signed: ReportVersion = {
    reportId: "42000000-0000-4000-8000-000000000008",
    reportVersionId,
    childId: otherChild,
    orgId: "42000000-0000-4000-8000-000000000009",
    assessmentId: "42000000-0000-4000-8000-000000000010",
    version: 1,
    revision: 5,
    status: "signed",
    conclusion: "旧版本专业结论。",
    period: { start: period.start, end: period.end, tz: timezone },
    scores: [
      {
        ...numbers,
        key: "assessmentScore",
        value: 0,
        unit: "score",
        period,
        calculationVersion: "test-v1",
        updatedAt: meta.serverTime,
      },
    ],
    scoreSource: {
      ...numbers,
      scaleId: "42000000-0000-4000-8000-000000000011",
      scaleVersionId: "42000000-0000-4000-8000-000000000012",
      scaleTitle: "隔离测试量表",
      version: 1,
      reviewRef: "42000000-0000-4000-8000-000000000013",
      completedAt: meta.serverTime,
      method: "sum",
    },
    authorId,
    submittedBy: authorId,
    reviewedBy: authorId,
    reviewedAt: meta.serverTime,
    signedBy: authorId,
    signedAt: meta.serverTime,
    returnReason: null,
    snapshotHash: "ab".repeat(32),
    notificationEventId: null,
    updatedAt: meta.serverTime,
    actions: [],
  };
  function reply(data: unknown, nextCursor: string | null = null): Response {
    return Response.json(
      { data, meta: { ...meta, nextCursor, hasMore: nextCursor !== null } },
      { headers: { "X-Request-ID": requestId } },
    );
  }
  let release = (_response: Response) => {};
  const delayed = new Promise<Response>((resolve) => {
    release = resolve;
  });
  const currentPeriod = { start: "2026-11-30", end: "2026-12-06", timezone };
  let allowed = true;
  const fetch = t.mock.method(globalThis, "fetch", async (path: string, init: RequestInit) => {
    assert.equal(new Headers(init.headers).has("X-Organization-ID"), false);
    assert.equal(init.method ?? "GET", "GET");
    const url = new URL(path, "https://shenban.example");
    if (url.pathname === `/api/v1/report-versions/${reportVersionId}`) {
      return allowed ? reply(signed) : new Response(null, { status: 403 });
    }
    if (url.pathname === `/api/v1/children/${childId}/reports`) {
      assert.equal(url.searchParams.get("start"), currentPeriod.start);
      assert.equal(url.searchParams.get("end"), currentPeriod.end);
      return delayed;
    }
    assert.equal(url.pathname, `/api/v1/children/${otherChild}/reports`);
    assert.equal(url.searchParams.get("start"), period.start);
    assert.equal(url.searchParams.get("end"), period.end);
    assert.equal(url.searchParams.get("status"), "signed");
    if (!url.searchParams.has("cursor")) return reply([signed], "after+first");
    assert.equal(url.searchParams.get("cursor"), "after+first");
    return reply([{ ...signed, reportVersionId: laterVersionId, version: 2 }]);
  });
  function access(id: string, signal = new AbortController().signal) {
    return {
      child: { childId: id, nickname: "测试儿童" },
      signal,
      current: () => !signal.aborted,
      verify: async () => true,
      requesterId: authorId,
      csrf: async () => "guardian-csrf-token",
      reject: () => false,
    };
  }
  const { SignedReports } = await import("../src/parent-reports/professional.ts");
  const view = new SignedReports();
  const rows = control("reports-professional-list");
  const status = control("reports-professional-status");
  const more = control("reports-professional-more");
  const ids = () => rows.children.map((row) => row.dataset.reportVersionId);

  const request = new AbortController();
  view.show({ week: "current", period: currentPeriod }, access(childId, request.signal));
  request.abort();
  view.show({ week: "previous", period }, access(otherChild));
  await setImmediate();
  assert.deepEqual(ids(), [reportVersionId]);
  assert.equal(more.hidden, false);
  release(
    reply([
      {
        ...signed,
        childId,
        period: { start: currentPeriod.start, end: currentPeriod.end, tz: timezone },
      },
    ]),
  );
  await setImmediate();
  assert.deepEqual(ids(), [reportVersionId]);

  more.dispatchEvent(new Event("click"));
  await setImmediate();
  assert.deepEqual(ids(), [reportVersionId, laterVersionId]);
  assert.equal(more.hidden, true);
  fetch.mock.mockImplementationOnce(async () => reply([]));
  view.show({ week: "previous", period }, access(otherChild));
  await setImmediate();
  assert.deepEqual(ids(), []);
  assert.equal(status.textContent, "上周暂无已签发的专业报告。");

  view.show({ reportVersionId }, access(childId));
  await setImmediate();
  assert.deepEqual(ids(), []);
  assert.match(status.textContent, /暂时无法读取签发报告/u);
  view.show({ reportVersionId }, access(otherChild));
  await setImmediate();
  assert.deepEqual(ids(), [reportVersionId]);
  const item = rows.children[0];
  assert.ok(item?.children.some(({ textContent }) => textContent === signed.conclusion));
  assert.ok(
    item?.children.some(({ children }) => children[0]?.textContent.startsWith("评估分数 0 分")),
  );
  assert.deepEqual(
    item?.children.at(-1)?.children.map(({ textContent }) => textContent),
    ["导出报告"],
  );
  allowed = false;
  view.show({ reportVersionId }, access(otherChild));
  await setImmediate();
  assert.deepEqual(ids(), []);
  assert.match(status.textContent, /无权查看/u);
});
