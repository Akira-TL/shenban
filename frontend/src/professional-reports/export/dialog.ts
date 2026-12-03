import { AccountError } from "../../account/api.ts";
import { normalizeExpression } from "../../expression-confirmation/workspace.ts";
import { RecordsError } from "../../expression-records/api.ts";
import { PlanError } from "../../plans/api.ts";
import {
  createReportExport,
  fetchReportExport,
  readExportOptions,
  readReportExport,
} from "./api.ts";
import type { ExportFormat, ExportOperation, ExportReceipt, ExportScope } from "./api.ts";
import { ExportView } from "./view.ts";

export interface ExportTarget extends ExportScope {
  readonly label: string;
  readonly version: number;
  readonly signal: AbortSignal;
  readonly csrf: (signal: AbortSignal) => Promise<string>;
}

type Action = "options" | "create" | "check" | "poll" | "download";

const maxTimerDelay = 2_147_483_647;
const expiryFormat = new Intl.DateTimeFormat("zh-CN", { dateStyle: "short", timeStyle: "short" });

function sameTarget(previous: ExportTarget | null, current: ExportTarget): boolean {
  return (
    previous?.signal === current.signal &&
    previous.childId === current.childId &&
    previous.reportVersionId === current.reportVersionId &&
    previous.requesterId === current.requesterId &&
    previous.orgId === current.orgId
  );
}

function status(receipt: ExportReceipt | null) {
  if (!receipt) return null;
  return receipt.deadline <= performance.now() ? "expired" : receipt.job.status;
}

function progress(receipt: ExportReceipt | null, verified: boolean): string {
  switch (status(receipt)) {
    case "queued":
      return "已受理导出申请，正在排队。";
    case "running":
      return "正在生成报告文件。";
    case "completed":
      return verified && receipt
        ? `文件已生成，有效期至 ${expiryFormat.format(new Date(receipt.job.expiresAt))}。`
        : "正在核对报告文件。";
    case "failed":
      if (receipt?.job.errorCode === "EXPORT_POLICY_UNAVAILABLE")
        return "导出审批已失效，请联系管理员核对。";
      if (receipt?.job.errorCode === "GRANT_DENIED") return "报告导出授权已失效，请重新核对权限。";
      if (receipt?.job.errorCode === "SESSION_EXPIRED")
        return "提交申请时的会话已失效，可重新申请。";
      return "报告文件生成失败，可重新申请。";
    case "expired":
      return "报告导出已过期，可重新申请。";
    default:
      return "";
  }
}

function failure(error: unknown): { status: number; message: string | undefined } {
  if (error instanceof PlanError || error instanceof AccountError || error instanceof RecordsError)
    return { status: error.status, message: error.message };
  return { status: 0, message: undefined };
}

export class ReportExportDialog {
  private readonly view: ExportView;
  private target: ExportTarget | null = null;
  private opener: HTMLButtonElement | null = null;
  private formats: readonly ExportFormat[] = [];
  private pending: ExportOperation | null = null;
  private canStartOver = false;
  private receipt: ExportReceipt | null = null;
  private verified = false;
  private message = "";
  private activity: { kind: Action; controller: AbortController } | null = null;
  private pollTimer: ReturnType<typeof setTimeout> | undefined;
  private expiryTimer: ReturnType<typeof setTimeout> | undefined;
  private fileTimer: ReturnType<typeof setTimeout> | undefined;
  private fileUrl: string | null = null;
  private readonly abortTarget = () => this.clear();

  constructor(dialog: HTMLDialogElement) {
    this.view = new ExportView(dialog);
    dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      this.dismiss();
    });
    this.view.close.addEventListener("click", () => this.dismiss());
    this.view.check.addEventListener("click", () => this.check());
    this.view.download.addEventListener("click", () => void this.download());
    this.view.form.addEventListener("input", () => this.view.clearError());
    this.view.form.addEventListener("submit", (event) => {
      event.preventDefault();
      this.submit();
    });
    document.addEventListener("visibilitychange", () => {
      if (document.hidden && this.target) this.clear();
    });
  }

  open(target: ExportTarget, opener: HTMLButtonElement): void {
    if (target.signal.aborted || this.view.dialog.open) return;
    if (!sameTarget(this.target, target)) {
      this.clear();
      this.target = target;
      target.signal.addEventListener("abort", this.abortTarget, { once: true });
    }
    this.opener = opener;
    this.view.show(target.label);
    if (this.pending) {
      this.view.setFormats(this.formats);
      this.view.restore(this.pending);
      this.paint();
    } else if (this.receipt) {
      this.message = "";
      if (this.terminal()) {
        if (status(this.receipt) === "expired") this.expire();
        this.paint();
      } else {
        void this.refresh("check");
      }
    } else {
      void this.loadOptions();
    }
  }

  clear(): void {
    this.target?.signal.removeEventListener("abort", this.abortTarget);
    this.target = null;
    this.resetResult();
    this.message = "";
    this.dismiss(false);
  }

  private dismiss(restoreFocus = true): void {
    const opener = this.opener;
    this.opener = null;
    if (this.pending && this.activity?.kind === "create")
      this.message = "导出申请结果尚未确认，请使用原格式和用途重试原申请。";
    this.stop();
    this.verified = false;
    this.view.clear();
    if (restoreFocus && opener?.isConnected && !opener.disabled && !opener.hidden) opener.focus();
  }

  private stop(): void {
    this.activity?.controller.abort();
    this.activity = null;
    clearTimeout(this.pollTimer);
    clearTimeout(this.expiryTimer);
    this.releaseFile();
  }

  private releaseFile(): void {
    clearTimeout(this.fileTimer);
    if (this.fileUrl) URL.revokeObjectURL(this.fileUrl);
    this.fileUrl = null;
  }

  private resetResult(): void {
    this.formats = [];
    this.pending = null;
    this.canStartOver = false;
    this.receipt = null;
    this.verified = false;
  }

  private terminal(): boolean {
    const phase = status(this.receipt);
    return phase === "failed" || phase === "expired";
  }

  private paint(): void {
    const busy = !!this.activity && this.activity.kind !== "poll";
    const form = !this.receipt && this.formats.length > 0;
    const canDownload = this.verified && status(this.receipt) === "completed";
    const check = this.terminal()
      ? "重新申请"
      : this.receipt && !canDownload
        ? "核对进度"
        : (!form && !this.receipt) || this.canStartOver
          ? "重新核对格式"
          : "";
    this.view.render({
      editable: form && !busy && !this.pending,
      pending: this.pending !== null,
      form,
      download: canDownload,
      check,
      status: this.message || progress(this.receipt, this.verified),
      busy,
    });
  }

  private check(): void {
    if (this.activity || (this.pending && !this.canStartOver)) return;
    if (this.receipt && !this.terminal()) {
      void this.refresh("check");
    } else {
      this.resetResult();
      void this.loadOptions();
    }
  }

  private async loadOptions(): Promise<void> {
    await this.run("options", "正在核对可用的导出格式…", async (target, signal) => {
      const options = await readExportOptions(target, signal);
      signal.throwIfAborted();
      this.formats = options.formats;
      this.view.setFormats(options.formats);
      this.message = options.formats.length
        ? ""
        : options.errorCode === "EXPORT_POLICY_UNAVAILABLE"
          ? "当前没有有效的报告导出审批，请联系管理员核对。"
          : "当前没有可用的报告导出格式，请联系管理员核对。";
    });
  }

  private submit(): void {
    if (this.activity || this.receipt || !this.formats.length || !this.view.dialog.open) return;
    const { view } = this;
    if (!this.pending) {
      const format = this.formats.find((item) => item === view.format.value);
      const purpose = normalizeExpression(view.purpose.value);
      if (!format) return view.invalid(view.format, "请选择可用的文件格式。");
      if (!purpose || [...purpose].length > 200 || /[\u0000\uD800-\uDFFF]/u.test(purpose))
        return view.invalid(view.purpose, "请输入 1 至 200 个字符的导出用途。");
      if (!view.confirmation.checked)
        return view.invalid(view.confirmation, "请确认导出范围与用途。");
      this.pending = { key: crypto.randomUUID(), format, purpose };
      view.restore(this.pending);
    }
    const operation = this.pending;
    this.canStartOver = false;
    void this.run("create", "正在提交导出申请…", async (target, signal) => {
      const csrf = await target.csrf(signal);
      signal.throwIfAborted();
      const receipt = await createReportExport(target, operation, csrf, signal);
      signal.throwIfAborted();
      this.pending = null;
      this.receipt = receipt;
      this.verified = false;
      this.message = "";
    });
  }

  private async refresh(kind: "check" | "poll"): Promise<void> {
    const receipt = this.receipt;
    if (!receipt || this.terminal()) return;
    await this.run(kind, kind === "check" ? "正在核对导出进度…" : "", async (target, signal) => {
      const current = await readReportExport(target, receipt, signal);
      signal.throwIfAborted();
      this.receipt = current;
      this.verified = true;
      this.message = "";
    });
  }

  private async download(): Promise<void> {
    const receipt = this.receipt;
    if (!receipt || !this.verified || status(receipt) !== "completed") return;
    if (this.activity?.kind === "poll") {
      this.activity.controller.abort();
      this.activity = null;
    }
    await this.run("download", "正在复核权限并下载报告…", async (target, signal) => {
      await target.csrf(signal);
      const current = await readReportExport(target, receipt, signal);
      signal.throwIfAborted();
      this.receipt = current;
      this.verified = true;
      this.message = "";
      if (status(current) !== "completed") return;
      const file = await fetchReportExport(target, current, signal);
      await target.csrf(signal);
      signal.throwIfAborted();
      if (status(current) === "expired") throw new PlanError("报告导出已过期。", 410);
      this.releaseFile();
      const url = URL.createObjectURL(file);
      this.fileUrl = url;
      const link = document.createElement("a");
      link.href = url;
      link.download = `声伴签发报告-第${target.version}版.${current.job.format}`;
      link.click();
      this.fileTimer = setTimeout(() => this.releaseFile(), 1_500);
    });
  }

  private async run(
    kind: Action,
    message: string,
    handle: (target: ExportTarget, signal: AbortSignal) => Promise<void>,
  ): Promise<void> {
    const target = this.target;
    if (this.activity || !target || target.signal.aborted || !this.view.dialog.open) return;
    const activity = { kind, controller: new AbortController() };
    this.activity = activity;
    clearTimeout(this.pollTimer);
    this.message = message;
    this.paint();
    const signal = AbortSignal.any([target.signal, activity.controller.signal]);
    try {
      await handle(target, signal);
    } catch (error) {
      if (!signal.aborted) this.fail(kind, error);
    } finally {
      if (this.activity === activity && !signal.aborted) {
        this.activity = null;
        this.schedule();
        this.paint();
      }
    }
  }

  private fail(kind: Action, error: unknown): void {
    const issue = failure(error);
    this.verified = false;
    this.releaseFile();
    if (
      [401, 403, 404].includes(issue.status) ||
      (error instanceof AccountError && issue.status === 409)
    ) {
      this.resetResult();
      this.view.setFormats([]);
      this.message =
        issue.status === 401
          ? "会话已失效，请重新登录后核对导出权限。"
          : (issue.message ?? "当前无权导出这份报告，或报告已不可用。");
    } else if (issue.status === 410) {
      this.expire();
    } else if (kind === "create") {
      const outcome = issue.status === 409 ? "申请发生冲突。" : "导出申请结果尚未确认。";
      this.canStartOver =
        error instanceof PlanError &&
        (error.code === "IDEMPOTENCY_MISMATCH" || error.code === "VALIDATION_FAILED");
      this.message = `${issue.message ?? outcome} 请使用原格式和用途重试原申请。`;
    } else {
      this.message = issue.message ?? "暂时无法核对报告导出，请重试。";
    }
  }

  private expire(): void {
    this.releaseFile();
    if (this.receipt) {
      this.receipt = {
        ...this.receipt,
        job: { ...this.receipt.job, status: "expired", fileRef: null },
      };
    } else {
      this.resetResult();
    }
    this.verified = false;
    this.message = "报告导出已过期，可重新申请。";
  }

  private schedule(): void {
    clearTimeout(this.pollTimer);
    clearTimeout(this.expiryTimer);
    const receipt = this.receipt;
    if (!receipt) return;
    const phase = status(receipt);
    if (phase === "expired") {
      this.expire();
      return;
    }
    if (phase === "failed") return;
    this.expiryTimer = setTimeout(
      () => {
        if (status(this.receipt) !== "expired") return this.schedule();
        this.stop();
        this.expire();
        this.paint();
      },
      Math.min(receipt.deadline - performance.now(), maxTimerDelay),
    );
    if (!this.message) {
      const delay = phase === "completed" && this.verified ? 5_000 : 1_000;
      this.pollTimer = setTimeout(() => void this.refresh("poll"), delay);
    }
  }
}
