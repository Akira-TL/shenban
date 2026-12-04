import { AccountError } from "../account/api.ts";
import { PlanError } from "../plans/api.ts";
import { control, statusText } from "../plans/navigation.ts";
import { readReportDraft } from "../professional-reports/api.ts";
import { reportActions } from "../professional-reports/contracts.ts";
import type { ReportAction, ReportVersion } from "../professional-reports/contracts.ts";
import { ReportExportDialog } from "../professional-reports/export/dialog.ts";
import { sameRevision, type ReportCommand } from "../professional-reports/writes.ts";
import { ReportConfirmation } from "./confirmation.ts";
import { canExportReport, verifyReportExportScope, verifyReportScope } from "./scope.ts";
import type { ReportContext } from "./scope.ts";
import { ReportTrends } from "./trends.ts";
import { paintReport } from "./view.ts";
import { mayAct, ReportSubmission, validateText, verifyReportRevision } from "./workflow.ts";

const article = control("report-detail", HTMLElement);
const title = control("report-heading", HTMLElement);
const feedback = control("report-feedback", HTMLElement);
const editor = control("report-edit-form", HTMLFormElement);
const input = control("report-conclusion-input", HTMLTextAreaElement);
const save = control("report-save", HTMLButtonElement);
const cancel = control("report-cancel-edit", HTMLButtonElement);
const repeat = control("report-retry-operation", HTMLButtonElement);
const readLatest = control("report-read-latest", HTMLButtonElement);
const exportButton = control("report-export", HTMLButtonElement);

const actionButtons = reportActions.map((action) => ({
  action,
  button: control(`report-${action}`, HTMLButtonElement),
}));
const success: Record<ReportAction, string> = {
  edit: "草稿已保存。",
  submit: "已提交复核。",
  approve: "该版本已批准。",
  return: "报告已退回。",
  sign: "该版本已签发。",
};

function retryable(error: unknown): boolean {
  if (!(error instanceof PlanError || error instanceof AccountError)) return false;
  return (
    error.status === 0 ||
    error.status === 429 ||
    error.status >= 500 ||
    (error instanceof PlanError && error.code === "IDEMPOTENCY_IN_PROGRESS")
  );
}

export class ReportDetail {
  private context: ReportContext | null = null;
  private report: ReportVersion | null = null;
  private editing = false;
  private busy = false;
  private conflict = false;
  private pending: ReportSubmission | null = null;
  private readonly confirmation = new ReportConfirmation((report, command) =>
    this.submit(report, command),
  );
  private readonly exportDialog = new ReportExportDialog(
    control("report-export-dialog", HTMLDialogElement),
  );
  private readonly trends: ReportTrends;

  constructor(
    private readonly updated: (context: ReportContext, report: ReportVersion) => void,
    private readonly rejectAccess: (error: unknown) => boolean,
  ) {
    this.trends = new ReportTrends(rejectAccess);
    for (const { action, button } of actionButtons) {
      button.addEventListener("click", () => this.begin(action));
    }
    exportButton.addEventListener("click", () => this.openExport());
    editor.addEventListener("submit", (event) => {
      event.preventDefault();
      if (!this.report || this.busy || this.pending || this.conflict || !this.editing) return;
      try {
        const conclusion = validateText(input.value, "结论", 10000);
        if (
          this.report.status !== "signed" &&
          this.report.status !== "returned" &&
          conclusion === this.report.conclusion
        ) {
          feedback.textContent = "结论内容未修改。";
          return;
        }
        this.submit(this.report, { action: "edit", conclusion });
      } catch (error) {
        feedback.textContent = statusText(error);
        input.focus();
      }
    });
    cancel.addEventListener("click", () => {
      this.editing = false;
      input.value = "";
      if (!this.conflict) feedback.textContent = "";
      this.renderActions();
      title.focus();
    });
    repeat.addEventListener("click", () => void this.send());
    readLatest.addEventListener("click", () => void this.reload());
  }

  needsLeaveWarning(): boolean {
    return (
      this.pending !== null || (this.editing && input.value !== (this.report?.conclusion ?? ""))
    );
  }

  clear(): void {
    this.context = null;
    this.report = null;
    this.editing = false;
    this.busy = false;
    this.conflict = false;
    this.pending = null;
    this.confirmation.clear();
    this.exportDialog.clear();
    this.trends.clear();
    input.value = "";
    feedback.textContent = "";
    paintReport(null);
    article.hidden = true;
    this.renderActions();
  }

  show(context: ReportContext, report: ReportVersion): void {
    if (this.context !== context || this.report?.reportVersionId !== report.reportVersionId)
      this.exportDialog.clear();
    this.context = context;
    this.report = report;
    article.hidden = false;
    paintReport(report);
    this.renderActions();
    this.trends.show(context, report);
  }

  private renderActions(): void {
    const { context, report, pending, editing, busy, conflict } = this;
    const enabled = context && !context.signedOnly && report;
    for (const { action, button } of actionButtons) {
      button.hidden =
        !enabled || editing || conflict || pending !== null || !mayAct(report, action);
      button.disabled = busy;
      if (action === "edit")
        button.textContent = report?.status === "signed" ? "编辑为新草稿" : "编辑结论";
    }
    editor.hidden = !enabled || !editing;
    input.disabled = busy || pending !== null;
    save.hidden = !enabled || !mayAct(report, "edit");
    save.disabled = busy || conflict || pending !== null;
    cancel.disabled = busy || pending !== null;
    repeat.hidden = pending === null || busy;
    readLatest.hidden = !conflict;
    readLatest.disabled = busy;
    exportButton.hidden = !context || report?.status !== "signed" || !canExportReport(context);
    exportButton.disabled = busy || editing;
    article.setAttribute("aria-busy", String(busy));
  }

  private openExport(): void {
    const { context, report } = this;
    if (
      !context ||
      report?.status !== "signed" ||
      exportButton.disabled ||
      !canExportReport(context)
    )
      return;
    this.exportDialog.open(
      {
        ...context.scope,
        reportVersionId: report.reportVersionId,
        version: report.version,
        label: `${context.child.nickname} · ${report.scoreSource.scaleTitle} · 第 ${report.version} 版（已签发）`,
        requesterId: context.identity.data.userId,
        signal: context.signal,
        csrf: async (signal) => {
          try {
            return await verifyReportExportScope(context, signal);
          } catch (error) {
            if (!signal.aborted && this.context === context && this.rejectAccess(error))
              control("report-main", HTMLElement).focus();
            throw error;
          }
        },
      },
      exportButton,
    );
  }

  private begin(action: ReportAction): void {
    const { context, report } = this;
    if (
      !context ||
      !report ||
      context.signedOnly ||
      context.signal.aborted ||
      this.busy ||
      this.pending ||
      this.conflict ||
      this.editing ||
      !mayAct(report, action)
    )
      return;
    feedback.textContent = "";
    if (action === "edit") {
      this.editing = true;
      input.value = report.conclusion ?? "";
      if (report.status === "signed") feedback.textContent = "保存后会创建下一版草稿。";
      this.renderActions();
      input.focus();
    } else if (action === "sign") {
      void this.prepareSign(context, report);
    } else if (action === "return") {
      this.confirmation.show(context, report, action);
    } else {
      this.submit(report, { action });
    }
  }

  private async prepareSign(context: ReportContext, report: ReportVersion): Promise<void> {
    this.busy = true;
    this.renderActions();
    feedback.textContent = "正在核对待签发版本…";
    try {
      await verifyReportScope(context);
      const confirmed = await verifyReportRevision(context, report, "sign");
      if (context.signal.aborted) return;
      feedback.textContent = "";
      this.confirmation.show(context, confirmed, "sign");
    } catch (error) {
      this.fail(context, error);
    } finally {
      if (!context.signal.aborted) {
        this.busy = false;
        this.renderActions();
      }
    }
  }

  private submit(report: ReportVersion, command: ReportCommand): void {
    const { context } = this;
    if (!context || context.signal.aborted || this.busy || this.pending || this.conflict) return;
    try {
      this.pending = new ReportSubmission(context, report, command);
      void this.send();
    } catch (error) {
      this.fail(context, error);
    }
  }

  private async send(): Promise<void> {
    const { context, pending } = this;
    if (!context || context.signal.aborted || !pending || this.busy) return;
    this.busy = true;
    feedback.textContent = "正在提交并核对结果…";
    this.renderActions();
    try {
      const result = await pending.send();
      if (context.signal.aborted) return;
      this.pending = null;
      this.editing = false;
      input.value = "";
      this.confirmation.clear();
      this.show(context, result);
      feedback.textContent = success[pending.action];
      this.updated(context, result);
      title.focus();
    } catch (error) {
      if (context.signal.aborted) return;
      if (!retryable(error)) this.pending = null;
      if (
        error instanceof PlanError &&
        error.status === 403 &&
        (pending.action === "approve" || pending.action === "return" || pending.action === "sign")
      )
        await this.recheckAfterDenial(context, error);
      else this.fail(context, error);
    } finally {
      if (!context.signal.aborted) {
        this.busy = false;
        this.renderActions();
        if (this.pending) repeat.focus();
      }
    }
  }

  private async recheckAfterDenial(context: ReportContext, error: PlanError): Promise<void> {
    const report = this.report;
    if (!report) return this.fail(context, error);
    article.hidden = true;
    this.trends.clear();
    try {
      const current = await readReportDraft(context.scope, report.reportId, context.signal);
      await verifyReportScope(context);
      if (context.signal.aborted) return;
      if (!sameRevision(current, report)) {
        article.hidden = false;
        this.confirmation.clear();
        this.fail(context, new PlanError("报告修订已有变化。", 409, "REVISION_CONFLICT"));
        return;
      }
      this.show(context, current);
      feedback.textContent = statusText(error);
      title.focus();
    } catch (verificationError) {
      if (!context.signal.aborted && !this.rejectAccess(verificationError))
        this.fail(context, error);
    }
  }

  private fail(context: ReportContext, error: unknown): void {
    if (context.signal.aborted || this.rejectAccess(error)) return;
    if (error instanceof PlanError && error.status === 409 && !retryable(error)) {
      this.conflict = true;
      feedback.textContent = this.editing
        ? "报告已变化。待保存结论已保留，请先读取当前版本并核对。"
        : `${statusText(error)} 请读取当前版本。`;
    } else if (this.pending) {
      feedback.textContent = `${statusText(error)} 请重试原操作以核对结果。`;
    } else {
      feedback.textContent = statusText(error);
    }
    this.renderActions();
  }

  private async reload(): Promise<void> {
    const { context, report } = this;
    if (!context || context.signal.aborted || !report || this.busy || !this.conflict) return;
    this.busy = true;
    feedback.textContent = "正在读取当前报告…";
    this.renderActions();
    try {
      const current = await readReportDraft(context.scope, report.reportId, context.signal);
      if (context.signal.aborted) return;
      this.conflict = false;
      this.show(context, current);
      feedback.textContent = this.editing
        ? "已读取当前结论。请核对保留的输入，并确认是否保存到当前版本。"
        : "已读取当前报告版本。";
      this.updated(context, current);
      if (this.editing) input.focus();
      else title.focus();
    } catch (error) {
      this.fail(context, error);
    } finally {
      if (!context.signal.aborted) {
        this.busy = false;
        this.renderActions();
      }
    }
  }
}
