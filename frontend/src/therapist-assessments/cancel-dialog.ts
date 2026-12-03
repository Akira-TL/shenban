import { control, statusText } from "../plans/navigation.ts";
import { canCancel } from "./actions.ts";
import type { Assessment } from "./contracts.ts";

interface Cancellation {
  task: Assessment;
  submit: (task: Assessment, reason: string) => Promise<void>;
}

export class CancelDialog {
  private readonly dialog = document.createElement("dialog");
  private readonly form: HTMLFormElement;
  private readonly reason: HTMLTextAreaElement;
  private readonly subject: HTMLElement;
  private readonly message: HTMLElement;
  private readonly confirm: HTMLButtonElement;
  private readonly close: HTMLButtonElement;
  private pending = false;
  private current: Cancellation | null = null;

  constructor() {
    this.dialog.className = "plan-dialog";
    this.dialog.id = "assessment-cancel-dialog";
    this.dialog.setAttribute("aria-labelledby", "assessment-cancel-title");
    this.dialog.innerHTML = `
      <form class="plan-dialog-form" id="assessment-cancel-form" novalidate>
        <h2 id="assessment-cancel-title">取消评估</h2>
        <p id="assessment-cancel-subject" class="assessment-subject"></p>
        <p class="plan-caption">取消后保留已有记录，任务将不能继续。</p>
        <label>取消原因 <textarea id="assessment-cancel-reason" rows="3" required autofocus></textarea></label>
        <p id="assessment-cancel-message" class="plan-error" role="status"></p>
        <div class="plan-dialog-actions">
          <button type="button" class="plan-button" id="assessment-cancel-close">返回</button>
          <button type="submit" class="plan-button assessment-danger" id="assessment-cancel-submit">
            确认取消评估
          </button>
        </div>
      </form>`;
    document.body.append(this.dialog);
    this.form = control("assessment-cancel-form", HTMLFormElement);
    this.reason = control("assessment-cancel-reason", HTMLTextAreaElement);
    this.subject = control("assessment-cancel-subject", HTMLElement);
    this.message = control("assessment-cancel-message", HTMLElement);
    this.confirm = control("assessment-cancel-submit", HTMLButtonElement);
    this.close = control("assessment-cancel-close", HTMLButtonElement);
    this.form.addEventListener("submit", (event) => {
      event.preventDefault();
      void this.submit();
    });
    this.close.addEventListener("click", () => this.dismiss());
    this.dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      if (!this.pending) this.dismiss();
    });
    this.reason.addEventListener("input", () => {
      this.message.textContent = "";
      this.reason.removeAttribute("aria-invalid");
    });
  }

  open(task: Assessment, child: string, submit: Cancellation["submit"]): void {
    this.dismiss();
    this.current = { task, submit };
    this.subject.textContent = `${child} · ${task.scaleTitle}`;
    this.dialog.showModal();
  }

  sync(task: Assessment): void {
    if (this.current?.task.assessmentId !== task.assessmentId) return;
    if (canCancel(task)) this.current.task = task;
    else this.dismiss();
  }

  dismiss(): void {
    this.current = null;
    this.dialog.close();
    this.subject.textContent = "";
    this.message.textContent = "";
    this.reason.value = "";
    this.reason.removeAttribute("aria-invalid");
    this.busy(false);
  }

  private busy(pending: boolean): void {
    this.pending = pending;
    this.reason.readOnly = pending;
    this.confirm.disabled = pending;
    this.close.disabled = pending;
    this.confirm.textContent = pending ? "正在取消…" : "确认取消评估";
  }

  private async submit(): Promise<void> {
    const current = this.current;
    if (!current || this.pending) return;
    const reason = this.reason.value.trim();
    if (!reason) {
      this.message.textContent = "请填写取消原因。";
      this.reason.setAttribute("aria-invalid", "true");
      this.reason.focus();
      return;
    }
    this.message.textContent = "";
    this.busy(true);
    try {
      await current.submit(current.task, reason);
      if (this.current === current) this.dismiss();
    } catch (error) {
      if (this.current === current) this.message.textContent = statusText(error);
    } finally {
      if (this.current === current) this.busy(false);
    }
  }
}
