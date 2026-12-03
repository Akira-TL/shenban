import { ChildrenError, readTrainingLimit, writeTrainingLimit } from "../api.ts";
import { isTrainingMinutes, type TrainingLimit } from "../contracts.ts";

export interface TrainingLimitScope {
  readonly childId: string;
  readonly nickname: string;
  readonly sessionId: string;
  readonly csrfToken: string;
}

function control<T extends HTMLElement>(name: string, kind: new () => T): T {
  const element = document.getElementById(`ch-training-limit-${name}`);
  if (!(element instanceof kind)) throw new Error(`训练时限缺少控件 ${name}`);
  return element;
}

export class TrainingLimitDialog {
  private readonly dialog = control("dialog", HTMLDialogElement);
  private readonly title = control("title", HTMLHeadingElement);
  private readonly subject = control("subject", HTMLParagraphElement);
  private readonly currentValue = control("current", HTMLParagraphElement);
  private readonly status = control("status", HTMLParagraphElement);
  private readonly fields = control("fields", HTMLFieldSetElement);
  private readonly enabled = control("enabled", HTMLInputElement);
  private readonly minutes = control("minutes", HTMLInputElement);
  private readonly retry = control("retry", HTMLButtonElement);
  private readonly save = control("save", HTMLButtonElement);
  private scope: TrainingLimitScope | null = null;
  private current: TrainingLimit | null = null;
  private pending: AbortController | null = null;
  private hasDraft = false;

  constructor(private readonly onExpired: (error: ChildrenError) => void) {
    const form = control("form", HTMLFormElement);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      void this.submit();
    });
    form.addEventListener("input", () => {
      if (this.current && !this.pending) this.status.textContent = "";
      this.updateControls();
    });
    control("close", HTMLButtonElement).addEventListener("click", () => this.close(true));
    this.dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      this.close(true);
    });
    this.retry.addEventListener("click", () => {
      this.status.focus();
      void this.read();
    });
  }

  sync(scope: TrainingLimitScope | null): void {
    if (
      this.scope &&
      (!scope ||
        scope.childId !== this.scope.childId ||
        scope.sessionId !== this.scope.sessionId ||
        scope.csrfToken !== this.scope.csrfToken)
    ) {
      this.close();
    }
  }

  open(scope: TrainingLimitScope): void {
    if (this.dialog.open) return;
    this.scope = scope;
    this.subject.textContent = `当前儿童 ${scope.nickname}`;
    this.dialog.showModal();
    this.title.focus();
    void this.read();
  }

  private close(restoreFocus = false): void {
    this.pending?.abort();
    this.pending = null;
    this.scope = null;
    this.current = null;
    this.hasDraft = false;
    this.enabled.checked = false;
    this.minutes.value = "";
    this.subject.textContent = "";
    this.status.textContent = "";
    this.currentValue.textContent = "";
    this.retry.hidden = true;
    this.updateControls();
    if (this.dialog.open) this.dialog.close();
    if (restoreFocus) document.getElementById("ch-training-limit-open")?.focus();
  }

  private updateControls(): void {
    this.fields.disabled = !this.hasDraft || this.pending !== null;
    this.minutes.disabled = !this.enabled.checked;
    this.save.disabled = this.fields.disabled || this.current === null;
  }

  private begin(message: string): AbortController {
    this.pending = new AbortController();
    this.retry.hidden = true;
    this.status.textContent = message;
    this.updateControls();
    return this.pending;
  }

  private finish(operation: AbortController): void {
    if (this.pending !== operation) return;
    this.pending = null;
    this.updateControls();
  }

  private showCurrent(limit: TrainingLimit): void {
    this.current = limit;
    this.currentValue.textContent =
      limit.maxMinutes === null ? "当前未设置时限。" : `当前时限为 ${limit.maxMinutes} 分钟。`;
  }

  private async read(): Promise<void> {
    const scope = this.scope;
    if (!scope || this.pending) return;
    const operation = this.begin("正在读取当前时限…");
    try {
      const limit = await readTrainingLimit(scope.childId, operation.signal);
      if (operation.signal.aborted) return;
      this.showCurrent(limit);
      if (this.hasDraft) {
        this.status.textContent = "已读取当前时限。你填写的内容已保留，请核对后保存。";
      } else {
        this.enabled.checked = limit.maxMinutes !== null;
        this.minutes.value = limit.maxMinutes === null ? "" : String(limit.maxMinutes);
        this.hasDraft = true;
        this.status.textContent = "";
      }
    } catch (error: unknown) {
      if (!operation.signal.aborted) this.failed(error, false);
    } finally {
      this.finish(operation);
    }
  }

  private async submit(): Promise<void> {
    const { scope, current, pending } = this;
    if (!scope || !current || pending) return;
    const maxMinutes = this.enabled.checked ? this.minutes.valueAsNumber : null;
    if (maxMinutes !== null && !isTrainingMinutes(maxMinutes)) {
      this.status.textContent = "请填写 1 至 60 之间的整数。";
      this.minutes.focus();
      return;
    }
    if (!navigator.onLine) {
      this.status.textContent = "请联网后再保存。你填写的内容已保留。";
      return;
    }
    this.status.focus();
    const operation = this.begin("正在保存时限…");
    try {
      const limit = await writeTrainingLimit(
        scope.childId,
        maxMinutes,
        current.revision,
        scope.csrfToken,
        operation.signal,
      );
      if (operation.signal.aborted) return;
      this.showCurrent(limit);
      this.status.textContent = "已保存。";
    } catch (error: unknown) {
      if (!operation.signal.aborted) this.failed(error, true);
    } finally {
      this.finish(operation);
    }
  }

  private failed(error: unknown, writing: boolean): void {
    const failure = error instanceof ChildrenError ? error : null;
    if (failure?.status === 401) {
      this.onExpired(failure);
      return;
    }
    this.current = null;
    this.currentValue.textContent = "";
    if (failure && [403, 404, 410].includes(failure.status)) {
      this.status.textContent =
        failure.status === 403
          ? "请使用这位孩子的主监护人账号核对和设置时限。"
          : "当前儿童档案或监护关联已不可用，请重新选择。";
      this.hasDraft = false;
      this.enabled.checked = false;
      this.minutes.value = "";
      return;
    }
    this.retry.hidden = false;
    this.status.textContent = writing
      ? failure?.status === 409 && failure.details?.currentRevision != null
        ? "时限已有更新。请重新读取，你填写的内容会保留。"
        : "尚未确认保存结果。请重新读取时限，你填写的内容会保留。"
      : "暂时无法读取当前时限，请检查网络后重试。";
  }
}
