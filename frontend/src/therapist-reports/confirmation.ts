import { control, statusText } from "../plans/navigation.ts";
import type { ReportVersion } from "../professional-reports/contracts.ts";
import type { ReportCommand } from "../professional-reports/writes.ts";
import type { ReportContext } from "./scope.ts";
import { validateText } from "./workflow.ts";

const dialog = control("report-dialog", HTMLDialogElement);
const form = control("report-dialog-form", HTMLFormElement);
const title = control("report-dialog-title", HTMLElement);
const subject = control("report-dialog-subject", HTMLElement);
const preview = control("report-sign-preview", HTMLElement);
const conclusion = control("report-sign-conclusion", HTMLElement);
const version = control("report-sign-version", HTMLElement);
const hash = control("report-sign-hash", HTMLElement);
const label = control("report-reason-label", HTMLLabelElement);
const reason = control("report-reason-input", HTMLTextAreaElement);
const feedback = control("report-dialog-error", HTMLElement);
const submit = control("report-dialog-submit", HTMLButtonElement);
const cancel = control("report-dialog-cancel", HTMLButtonElement);

interface Confirmation {
  readonly context: ReportContext;
  readonly report: ReportVersion;
  readonly action: "sign" | "return";
}

export class ReportConfirmation {
  private selection: Confirmation | null = null;

  constructor(confirmed: (report: ReportVersion, command: ReportCommand) => void) {
    cancel.addEventListener("click", () => this.close());
    dialog.addEventListener("cancel", () => this.close());
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const selection = this.selection;
      if (!dialog.open || !selection || selection.context.signal.aborted) return;
      let command: ReportCommand;
      try {
        command =
          selection.action === "return"
            ? { action: "return", reason: validateText(reason.value, "退回理由", 1000) }
            : { action: "sign" };
      } catch (error) {
        feedback.textContent = statusText(error);
        reason.focus();
        return;
      }
      this.close();
      confirmed(selection.report, command);
    });
  }

  show(context: ReportContext, report: ReportVersion, action: Confirmation["action"]): void {
    this.selection = { context, report, action };
    const signing = action === "sign";
    title.textContent = signing ? "确认签发报告" : "退回报告";
    subject.textContent = `${context.child.nickname} · 第 ${report.version} 版 · 修订 ${report.revision}`;
    preview.hidden = !signing;
    conclusion.textContent = signing ? report.conclusion : "";
    version.textContent = signing ? report.reportVersionId : "";
    hash.textContent = signing ? report.snapshotHash : "";
    label.hidden = signing;
    submit.textContent = signing ? "确认签发此版本" : "确认退回";
    feedback.textContent = "";
    dialog.showModal();
    if (!signing) reason.focus();
  }

  private close(): void {
    this.selection = null;
    if (dialog.open) dialog.close();
    subject.textContent = "";
    conclusion.textContent = "";
    version.textContent = "";
    hash.textContent = "";
    feedback.textContent = "";
  }

  clear(): void {
    this.close();
    reason.value = "";
  }
}
