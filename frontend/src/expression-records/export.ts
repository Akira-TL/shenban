import type { IdentityResponse } from "../account/contracts.ts";
import { normalizeExpression } from "../expression-confirmation/workspace.ts";
import { RecordsError } from "./api.ts";
import { createExport, fetchExportFile, readExport } from "./export-api.ts";
import type { ExportOperation, ExportRequest, ExportScope } from "./export-api.ts";
import { element, notice } from "./view.ts";

interface ExportControls {
  readonly denied: (error: unknown) => boolean;
  readonly session: (signal: AbortSignal) => Promise<IdentityResponse>;
}

type Action = "create" | "refresh" | "download";

interface ActiveRequest {
  readonly action: Action;
  readonly controller: AbortController;
}

const expiryDisplay = new Intl.DateTimeFormat("zh-CN", {
  dateStyle: "short",
  timeStyle: "short",
});

function pending(job: ExportRequest): boolean {
  return job.status === "queued" || job.status === "running";
}

function jobMessage(job: ExportRequest): string {
  switch (job.status) {
    case "queued":
      return "导出申请已受理，正在排队。";
    case "running":
      return "正在生成导出文件。";
    case "completed":
      return "文件已生成，有效期至 " + expiryDisplay.format(new Date(job.expiresAt)) + "。";
    case "failed":
      return "文件生成失败。可以重新申请。";
    case "expired":
      return "文件已过期。可以重新申请。";
  }
}

export class RecordExport {
  private readonly dialog = element<HTMLDialogElement>("record-export");
  private readonly openButton = element<HTMLButtonElement>("open-export");
  private readonly closeButton = element<HTMLButtonElement>("close-export");
  private readonly form = element<HTMLFormElement>("export-form");
  private readonly purpose = element<HTMLTextAreaElement>("export-purpose");
  private readonly cancel = element<HTMLButtonElement>("cancel-export");
  private readonly submitButton = element<HTMLButtonElement>("confirm-export");
  private readonly retry = element<HTMLButtonElement>("retry-export");
  private readonly status = element("export-message");
  private readonly refresh = element<HTMLButtonElement>("refresh-export");
  private readonly newRequest = element<HTMLButtonElement>("new-export");
  private readonly download = element<HTMLButtonElement>("download-export");
  private readonly urls = new Set<string>();
  private scope: ExportScope | null = null;
  private operation: ExportOperation | null = null;
  private job: ExportRequest | null = null;
  private request: ActiveRequest | null = null;
  private verifiedJob = false;
  private message = "";

  constructor(private readonly controls: ExportControls) {
    this.openButton.addEventListener("click", () => this.show());
    this.closeButton.addEventListener("click", () => this.close());
    this.cancel.addEventListener("click", () => this.close());
    this.dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      this.close();
    });
    this.form.addEventListener("submit", (event) => {
      event.preventDefault();
      void this.submit();
    });
    this.purpose.addEventListener("input", () => this.invalidPurpose(""));
    this.retry.addEventListener("click", () => void this.submit());
    this.refresh.addEventListener("click", () => void this.observe());
    this.download.addEventListener("click", () => void this.saveFile());
    this.newRequest.addEventListener("click", () => {
      this.clearDraft();
      this.render();
      this.purpose.focus();
    });
  }

  bind(scope: ExportScope | null): void {
    this.abort();
    for (const url of this.urls) URL.revokeObjectURL(url);
    this.urls.clear();
    if (this.dialog.open) this.dialog.close();
    this.scope = scope;
    this.openButton.disabled = scope === null;
    element("export-child").textContent = scope?.nickname ?? "";
    this.clearDraft();
    this.render();
  }

  private clearDraft(): void {
    this.operation = null;
    this.job = null;
    this.verifiedJob = false;
    this.message = "";
    this.form.reset();
    this.invalidPurpose("");
  }

  private show(): void {
    if (!this.scope || this.dialog.open) return;
    this.dialog.showModal();
    element("export-title").focus();
    if (this.job) void this.observe();
  }

  private close(): void {
    if (!this.dialog.open || this.blocking()) return;
    this.abort();
    if (!this.operation && !this.job) this.clearDraft();
    this.verifiedJob = false;
    this.render();
    this.dialog.close();
    this.openButton.focus();
  }

  private abort(): void {
    this.request?.controller.abort();
    this.request = null;
  }

  private blocking(): boolean {
    return this.request?.action === "create" || this.request?.action === "download";
  }

  private invalidPurpose(message: string): void {
    this.purpose.setAttribute("aria-invalid", String(Boolean(message)));
    notice(element("export-purpose-error"), message);
  }

  private render(): void {
    const busy = this.request !== null;
    const locked = this.blocking();
    this.closeButton.disabled = locked;
    this.cancel.disabled = locked;
    this.form.hidden = this.job !== null;
    this.purpose.readOnly = this.operation !== null;
    this.submitButton.hidden = this.operation !== null && !locked;
    this.submitButton.disabled = busy;
    this.retry.hidden = this.operation === null || locked;
    this.retry.disabled = busy;
    element("export-job-actions").hidden = this.job === null;
    this.refresh.disabled = busy;
    this.newRequest.hidden =
      !this.verifiedJob || (this.job?.status !== "failed" && this.job?.status !== "expired");
    this.download.hidden = !this.verifiedJob || this.job?.status !== "completed";
    this.download.disabled = busy;
    notice(this.status, this.message || (this.verifiedJob && this.job ? jobMessage(this.job) : ""));
  }

  private async run(
    action: Action,
    message: string,
    execute: (scope: ExportScope, signal: AbortSignal) => Promise<void>,
  ): Promise<void> {
    if (!this.dialog.open || !this.scope || this.request) return;
    const request = { action, controller: new AbortController() };
    this.request = request;
    this.message = message;
    this.render();
    try {
      await execute(this.scope, request.controller.signal);
      request.controller.signal.throwIfAborted();
      this.message = "";
    } catch (error) {
      if (this.request !== request || this.controls.denied(error)) return;
      this.message = error instanceof RecordsError ? error.message : "连接中断，请重试。";
      if (action === "create" && !(error instanceof RecordsError && error.uncertain))
        this.operation = null;
      if (action !== "create") this.verifiedJob = false;
    } finally {
      if (this.request === request) {
        this.request = null;
        this.render();
      }
    }
  }

  private async submit(): Promise<void> {
    if (!this.scope || this.job || this.request) return;
    const purpose = normalizeExpression(this.purpose.value);
    if (!purpose || [...purpose].length > 200) {
      this.invalidPurpose("请填写 1 至 200 字的导出用途。");
      this.purpose.focus();
      return;
    }
    const operation = this.operation ?? { key: crypto.randomUUID(), purpose };
    this.operation = operation;
    await this.run("create", "正在提交导出申请…", async (scope, signal) => {
      const session = await this.controls.session(signal);
      const job = await createExport(scope, operation, session.meta.csrfToken, signal);
      signal.throwIfAborted();
      this.operation = null;
      this.purpose.value = "";
      this.job = job;
      this.verifiedJob = true;
    });
    if (this.job) {
      this.status.focus();
      if (pending(this.job)) await this.observe();
    }
  }

  private async observe(): Promise<void> {
    const previous = this.job;
    if (!previous || this.request) return;
    this.verifiedJob = false;
    await this.run("refresh", "正在核对导出进度…", async (scope, signal) => {
      await this.controls.session(signal);
      const stop = performance.now() + 22_000;
      let job = previous;
      do {
        job = await readExport(scope, job, signal);
        signal.throwIfAborted();
        this.job = job;
        this.verifiedJob = true;
        this.message = "";
        this.render();
        if (!pending(job) || performance.now() >= stop) return;
        await new Promise<void>((resolve) => window.setTimeout(resolve, 1200));
        signal.throwIfAborted();
      } while (performance.now() < stop);
    });
  }

  private async saveFile(): Promise<void> {
    const job = this.job;
    if (!this.verifiedJob || job?.status !== "completed" || !job.fileRef) return;
    await this.run("download", "正在下载导出文件…", async (_scope, signal) => {
      await this.controls.session(signal);
      const file = await fetchExportFile(job, signal);
      await this.controls.session(signal);
      signal.throwIfAborted();
      const url = URL.createObjectURL(file);
      this.urls.add(url);
      const link = document.createElement("a");
      link.href = url;
      link.download = "声伴表达记录.json";
      link.click();
      window.setTimeout(() => {
        URL.revokeObjectURL(url);
        this.urls.delete(url);
      }, 1500);
    });
  }
}
