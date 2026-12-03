import assert from "node:assert/strict";
import { test, type TestContext } from "node:test";
import { setImmediate } from "node:timers/promises";
import "../../grants/controller/test-loader.ts";
import type { ExportTarget } from "../../professional-reports/export/dialog.ts";

const { readExportOptions } = await import("../../professional-reports/export/api.ts");
const { ReportExportDialog } = await import("../../professional-reports/export/dialog.ts");

const childId = "39000000-0000-4000-8000-000000000001";
const reportVersionId = "39000000-0000-4000-8000-000000000002";
const requesterId = "39000000-0000-4000-8000-000000000003";
const orgId = "39000000-0000-4000-8000-000000000004";
const requestId = "39000000-0000-4000-8000-000000000005";
const exportId = "39000000-0000-4000-8000-000000000006";
const fileRef = "39000000-0000-4000-8000-000000000007";
const target = { childId, reportVersionId, requesterId };
const optionsPath = `/api/v1/report-versions/${reportVersionId}/export-options`;
const jobPath = `/api/v1/exports/${exportId}`;
const purpose = "复核已签发的评估结论";

interface ResponseOptions {
  status?: number;
  operationId?: string | null;
  revision?: number | null;
  serverTime?: string;
}

function reply(data: unknown, options: ResponseOptions = {}) {
  const {
    status = 200,
    operationId = null,
    revision = null,
    serverTime = "2026-12-03T03:00:00Z",
  } = options;
  return Response.json(
    {
      data,
      meta: {
        requestId,
        serverTime,
        hasMore: false,
        nextCursor: null,
        operationId,
        revision,
      },
    },
    { status, headers: { "X-Request-ID": requestId } },
  );
}

function problem(status: number, code: string, message: string) {
  return Response.json(
    {
      error: { requestId, code, message, retryable: false, currentRevision: null, fieldErrors: [] },
    },
    { status, headers: { "X-Request-ID": requestId } },
  );
}

function job(status: "queued" | "running" | "completed" | "failed", revision: number) {
  return {
    exportId,
    requesterId,
    childId,
    resourceType: "report_versions",
    filterSnapshot: { reportVersionId },
    format: "pdf",
    purpose,
    status,
    expiresAt: "2026-12-03T03:05:00Z",
    fileRef: status === "completed" ? fileRef : null,
    errorCode: status === "failed" ? "EXPORT_GENERATION_FAILED" : null,
    revision,
  };
}

function dialogFixture(t: TestContext) {
  const controls = new Map<string, Control>();
  const doc = Object.assign(new EventTarget(), {
    activeElement: null as Control | null,
    hidden: false,
    createElement(name: string) {
      assert.equal(name, "a");
      return element("download-link");
    },
  });
  class Control extends EventTarget {
    value = "";
    textContent = "";
    hidden = false;
    disabled = false;
    isConnected = true;
    checked = false;
    open = false;
    href = "";
    download = "";
    readonly id: string;
    readonly attrs = new Map<string, string>();
    children: { readonly value: string }[] = [];

    constructor(id: string) {
      super();
      this.id = id;
    }

    querySelector(selector: string): Control {
      return element(selector.replace(/^#report-export-/, ""));
    }

    replaceChildren(...children: { readonly value: string }[]): void {
      this.children = children;
      this.value = children[0]?.value ?? "";
    }

    setAttribute(name: string, value: string): void {
      this.attrs.set(name, value);
    }

    removeAttribute(name: string): void {
      this.attrs.delete(name);
    }

    contains(): boolean {
      return true;
    }

    closest(selector: string): Control | null {
      return selector === "[hidden]" && this.hidden ? this : null;
    }

    matches(selector: string): boolean {
      return selector === ":disabled" && this.disabled;
    }

    focus(): void {
      doc.activeElement = this;
    }

    click(): void {
      this.dispatchEvent(new Event("click"));
    }

    showModal(): void {
      this.open = true;
    }

    close(): void {
      this.open = false;
    }
  }

  function element(id: string): Control {
    const stored = controls.get(id) ?? new Control(id);
    controls.set(id, stored);
    return stored;
  }

  const globals = {
    document: doc,
    Option: class {
      readonly value: string;

      constructor(_text: string, value: string) {
        this.value = value;
      }
    },
  };
  for (const [key, value] of Object.entries(globals)) {
    const original = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, { value, configurable: true });
    t.after(() => {
      if (original) Object.defineProperty(globalThis, key, original);
      else Reflect.deleteProperty(globalThis, key);
    });
  }

  const dialog = element("dialog");
  const opener = element("opener");
  const controller = new ReportExportDialog(dialog as unknown as HTMLDialogElement);
  t.after(() => controller.clear());
  const scope: Omit<ExportTarget, "signal"> = {
    ...target,
    orgId,
    label: "测试儿童 · 测试量表 · 第 3 版（已签发）",
    version: 3,
    csrf: async () => "csrf-token-3",
  };
  return {
    doc,
    element,
    scope,
    open: (signal: AbortSignal, exportTarget = scope) =>
      controller.open({ ...exportTarget, signal }, opener as unknown as HTMLButtonElement),
    submit: () => element("form").dispatchEvent(new Event("submit", { cancelable: true })),
  };
}

test("只使用同一儿童、确切签发版本和所选机构的服务端导出格式", async (t) => {
  const signal = new AbortController().signal;
  const addresses: (string | null)[] = [];
  const fetch = t.mock.method(globalThis, "fetch", async (path: string, init: RequestInit) => {
    assert.equal(path, optionsPath);
    assert.equal(init.cache, "no-store");
    addresses.push(new Headers(init.headers).get("X-Organization-ID"));
    return reply({ childId, reportVersionId, formats: [], errorCode: "EXPORT_POLICY_UNAVAILABLE" });
  });

  assert.deepEqual(await readExportOptions(target, signal), {
    childId,
    reportVersionId,
    formats: [],
    errorCode: "EXPORT_POLICY_UNAVAILABLE",
  });
  fetch.mock.mockImplementationOnce(async (path: string, init: RequestInit) => {
    assert.equal(path, optionsPath);
    addresses.push(new Headers(init.headers).get("X-Organization-ID"));
    return reply({ childId, reportVersionId, formats: ["pdf"], errorCode: null });
  });
  assert.deepEqual((await readExportOptions({ ...target, orgId }, signal)).formats, ["pdf"]);
  assert.deepEqual(addresses, [null, orgId]);

  fetch.mock.mockImplementationOnce(async () =>
    reply({ childId, reportVersionId: requestId, formats: ["json"], errorCode: null }),
  );
  await assert.rejects(readExportOptions(target, signal), /范围/u);

  fetch.mock.mockImplementationOnce(async () =>
    problem(403, "GRANT_DENIED", "当前机构无权导出该报告。"),
  );
  await assert.rejects(readExportOptions({ ...target, orgId }, signal), /当前机构无权导出该报告/u);
});

test("确认范围后同键同正文重试，核对完成才下载实际文件，失权清除下载入口", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const form = dialogFixture(t);
  const signal = new AbortController().signal;
  const posts: { key: string | null; body: unknown }[] = [];
  const blobs: Blob[] = [];
  const released: string[] = [];
  let jobReads = 0;
  let denied = false;
  const payload = new TextEncoder().encode("%PDF-1.7\n合成签发报告\n%%EOF");
  t.mock.method(URL, "createObjectURL", (value: Blob) => {
    blobs.push(value);
    return "blob:report-test";
  });
  t.mock.method(URL, "revokeObjectURL", (url: string) => released.push(url));
  t.mock.method(globalThis, "fetch", async (path: string, init: RequestInit) => {
    const headers = new Headers(init.headers);
    assert.equal(headers.get("X-Organization-ID"), orgId);
    if (path === optionsPath)
      return reply({ childId, reportVersionId, formats: ["pdf"], errorCode: null });
    if (path === "/api/v1/exports") {
      const key = headers.get("Idempotency-Key");
      assert.equal(init.method, "POST");
      assert.equal(headers.get("X-CSRF-Token"), "csrf-token-3");
      posts.push({ key, body: init.body });
      if (posts.length === 1) return problem(409, "IDEMPOTENCY_MISMATCH", "导出申请发生冲突。");
      if (posts.length === 2) throw new Error("丢失提交回执");
      return reply(job("completed", 3), { status: 202, operationId: key, revision: 3 });
    }
    if (path === jobPath) {
      jobReads += 1;
      return reply(job("completed", 3), { revision: 3 });
    }
    assert.equal(path, `${jobPath}/download`);
    assert.ok(jobReads >= 2);
    assert.equal(headers.get("Accept"), "application/pdf");
    if (denied) return problem(403, "GRANT_DENIED", "报告导出授权已撤回。");
    return new Response(payload, { headers: { "Content-Type": "application/pdf" } });
  });

  form.open(signal);
  await setImmediate();
  assert.equal(form.doc.activeElement, form.element("title"));
  assert.match(form.element("scope").textContent, /测试儿童.*第 3 版/u);
  assert.deepEqual(
    form.element("format").children.map(({ value }) => value),
    ["pdf"],
  );
  form.submit();
  assert.equal(form.doc.activeElement, form.element("purpose"));
  form.element("purpose").value = `  ${purpose}　`;
  form.submit();
  assert.equal(form.doc.activeElement, form.element("confirm"));
  assert.equal(posts.length, 0);
  form.element("confirm").checked = true;
  form.submit();
  await setImmediate();
  assert.match(form.element("status").textContent, /冲突/u);
  form.submit();
  await setImmediate();
  assert.match(form.element("status").textContent, /重试原申请/u);
  form.element("dialog").dispatchEvent(new Event("cancel", { cancelable: true }));
  assert.equal(form.doc.activeElement, form.element("opener"));
  form.open(signal);
  assert.equal(form.element("purpose").value, purpose);
  form.submit();
  await setImmediate();
  assert.equal(posts.length, 3);
  assert.match(posts[0]?.key ?? "", /^[a-f\d-]{36}$/u);
  assert.deepEqual(posts[0], posts[1]);
  assert.deepEqual(posts[0], posts[2]);
  assert.deepEqual(JSON.parse(String(posts[0]?.body)), {
    resourceType: "report_versions",
    childId,
    filters: { reportVersionId },
    format: "pdf",
    purpose,
  });

  assert.equal(form.element("download").hidden, true);
  t.mock.timers.tick(1_000);
  await setImmediate();
  assert.equal(form.element("download").hidden, false);
  form.element("download").click();
  await setImmediate();
  assert.equal(blobs.length, 1);
  assert.deepEqual(new Uint8Array((await blobs[0]?.arrayBuffer()) ?? []), payload);
  assert.equal(form.element("download-link").download, "声伴签发报告-第3版.pdf");

  denied = true;
  form.element("download").click();
  await setImmediate();
  assert.equal(blobs.length, 1);
  assert.deepEqual(released, ["blob:report-test"]);
  assert.equal(form.element("download").hidden, true);
  assert.match(form.element("status").textContent, /无法访问|撤回/u);
});

test("切换儿童时中止正在下载的文件，并清理旧报告的弹层和选择", async (t) => {
  const form = dialogFixture(t);
  const active = new AbortController();
  const nextChild = "39000000-0000-4000-8000-000000000008";
  const nextVersion = "39000000-0000-4000-8000-000000000009";
  let resolve: (response: Response) => void = () => assert.fail("下载请求尚未开始");
  const promise = new Promise<Response>((accept) => {
    resolve = accept;
  });
  const downloads: (AbortSignal | null | undefined)[] = [];
  const save = t.mock.method(URL, "createObjectURL", () => "blob:report-test");
  t.mock.method(globalThis, "fetch", async (path: string, init: RequestInit) => {
    if (path === optionsPath)
      return reply({ childId, reportVersionId, formats: ["pdf"], errorCode: null });
    if (path === `/api/v1/report-versions/${nextVersion}/export-options`) {
      return reply({
        childId: nextChild,
        reportVersionId: nextVersion,
        formats: [],
        errorCode: "EXPORT_POLICY_UNAVAILABLE",
      });
    }
    if (path === "/api/v1/exports") return reply(job("queued", 1), { status: 202, revision: 1 });
    if (path === jobPath) return reply(job("completed", 2), { revision: 2 });
    assert.equal(path, `${jobPath}/download`);
    downloads.push(init.signal);
    return promise;
  });

  form.open(active.signal);
  await setImmediate();
  form.element("purpose").value = purpose;
  form.element("confirm").checked = true;
  form.submit();
  await setImmediate();
  assert.match(form.element("status").textContent, /排队/u);
  form.element("check").click();
  await setImmediate();
  form.element("download").click();
  await setImmediate();
  assert.equal(downloads.length, 1);

  active.abort();
  assert.equal(downloads[0]?.aborted, true);
  assert.equal(form.element("dialog").open, false);
  assert.equal(form.element("purpose").value, "");
  form.open(new AbortController().signal, {
    ...form.scope,
    childId: nextChild,
    reportVersionId: nextVersion,
    label: "下一名儿童 · 第 1 版（已签发）",
  });
  resolve(new Response("%PDF-1.7", { headers: { "Content-Type": "application/pdf" } }));
  await setImmediate();
  assert.equal(save.mock.callCount(), 0);
  assert.equal(form.element("download").hidden, true);
  assert.match(form.element("scope").textContent, /下一名儿童/u);
  assert.match(form.element("status").textContent, /没有有效的报告导出审批/u);
});

test("生成失败和已过服务端截止时刻的结果都禁止下载", async (t) => {
  const form = dialogFixture(t);
  let phase: "running" | "failed" | "completed" = "running";
  const fetch = t.mock.method(globalThis, "fetch", async (path: string) => {
    if (path === optionsPath)
      return reply({ childId, reportVersionId, formats: ["pdf"], errorCode: null });
    if (path === "/api/v1/exports") return reply(job("queued", 1), { status: 202, revision: 1 });
    assert.equal(path, jobPath);
    return reply(job(phase, phase === "running" ? 2 : 3), {
      serverTime: phase === "completed" ? "2026-12-03T03:05:01Z" : undefined,
    });
  });

  form.open(new AbortController().signal);
  await setImmediate();
  for (const expected of ["生成失败", "已过期"]) {
    form.element("purpose").value = purpose;
    form.element("confirm").checked = true;
    form.submit();
    await setImmediate();
    if (phase === "running") {
      form.element("check").click();
      await setImmediate();
      assert.match(form.element("status").textContent, /正在生成/u);
      phase = "failed";
    }
    form.element("check").click();
    await setImmediate();
    assert.equal(form.element("download").hidden, true);
    assert.ok(form.element("status").textContent.includes(expected));
    assert.equal(form.element("check").textContent, "重新申请");
    phase = "completed";
    form.element("check").click();
    await setImmediate();
  }
  assert.ok(fetch.mock.calls.every(({ arguments: [path] }) => path !== `${jobPath}/download`));
});
