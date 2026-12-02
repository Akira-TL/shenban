import { normalizeExpression } from "../expression-confirmation/workspace.ts";
import { readRecord, RecordsError } from "./api.ts";
import type { ExpressionRecord } from "./api.ts";
import { requestRecordDeletion, verifyRecordDeletion } from "./delete-api.ts";
import type { DeletionOperation } from "./delete-api.ts";
import { element, notice, recordMetadata } from "./view.ts";

interface DeleteHost {
  readonly denied: (error: unknown) => boolean;
  readonly csrf: (signal: AbortSignal) => Promise<string>;
  readonly back: (record: ExpressionRecord | null) => void;
  readonly leave: () => void;
  readonly deleted: () => void;
}

interface DeleteScope {
  readonly requesterId: string;
  readonly dates: Intl.DateTimeFormat;
}

type DeleteStep =
  | { readonly kind: "confirm" }
  | { readonly kind: "conflict" }
  | { readonly kind: "retry"; readonly operation: DeletionOperation }
  | { readonly kind: "receipt"; readonly jobId: string };

interface Deletion extends DeleteScope {
  readonly controller: AbortController;
  record: ExpressionRecord;
  step: DeleteStep;
  busy: boolean;
  message: string;
}

export class RecordDelete {
  private readonly panel = element("record-delete");
  private readonly form = element<HTMLFormElement>("delete-form");
  private readonly confirmed = element("delete-confirmed");
  private readonly metadata = element("delete-metadata");
  private readonly reason = element<HTMLTextAreaElement>("delete-reason");
  private readonly reasonError = element("delete-reason-error");
  private readonly status = element("delete-status");
  private readonly cancel = element<HTMLButtonElement>("cancel-delete");
  private readonly confirm = element<HTMLButtonElement>("confirm-delete");
  private readonly review = element<HTMLButtonElement>("read-delete-revision");
  private readonly retry = element<HTMLButtonElement>("retry-delete");
  private readonly readJob = element<HTMLButtonElement>("read-delete-job");
  private current: Deletion | null = null;

  constructor(private readonly host: DeleteHost) {
    this.form.addEventListener("submit", (event) => {
      event.preventDefault();
      this.submit();
    });
    this.reason.addEventListener("input", () => this.reasonFeedback(""));
    this.cancel.addEventListener("click", () => this.dismiss());
    this.review.addEventListener("click", () => void this.readCurrent());
    this.retry.addEventListener("click", () => {
      const current = this.current;
      if (current?.step.kind === "retry" && !current.busy)
        void this.send(current, current.step.operation);
    });
    this.readJob.addEventListener("click", () => {
      const current = this.current;
      if (current?.step.kind === "receipt" && !current.busy)
        void this.checkReceipt(current, current.step.jobId);
    });
  }

  get active(): boolean {
    return this.current !== null;
  }

  open(record: ExpressionRecord, { requesterId, dates }: DeleteScope): void {
    this.current = {
      record,
      requesterId,
      dates,
      controller: new AbortController(),
      step: { kind: "confirm" },
      busy: false,
      message: "",
    };
    this.draw();
  }

  clear(): void {
    this.current?.controller.abort();
    this.current = null;
    this.form.reset();
    this.reasonFeedback("");
    this.draw();
  }

  dismiss(): void {
    const current = this.current;
    if (!current || (current.busy && current.step.kind !== "conflict")) return;
    if (current.step.kind === "retry" || current.step.kind === "receipt") {
      this.host.leave();
      return;
    }
    const record = current.step.kind === "confirm" ? current.record : null;
    this.clear();
    this.host.back(record);
  }

  private reasonFeedback(message: string): void {
    this.reason.setAttribute("aria-invalid", String(!!message));
    notice(this.reasonError, message);
  }

  private submit(): void {
    const current = this.current;
    if (!current || current.busy || current.step.kind !== "confirm") return;
    const reason = normalizeExpression(this.reason.value);
    if (!reason || [...reason].length > 200) {
      this.reasonFeedback(reason ? "删除原因最多 200 字。" : "请输入删除原因。");
      this.reason.focus();
      return;
    }
    this.reasonFeedback("");
    void this.send(current, {
      key: crypto.randomUUID(),
      reason,
      expectedRevision: current.record.revision,
    });
  }

  private start(current: Deletion, message: string): void {
    current.busy = true;
    current.message = message;
    this.draw();
    this.status.focus();
  }

  private finish(current: Deletion): void {
    if (this.current !== current) return;
    current.busy = false;
    this.draw();
  }

  private async send(current: Deletion, operation: DeletionOperation): Promise<void> {
    this.start(current, "正在提交删除请求…");
    const { record, controller } = current;
    let jobId: string;
    try {
      const csrf = await this.host.csrf(controller.signal);
      if (this.current !== current) return;
      jobId = await requestRecordDeletion(record.recordId, operation, csrf, controller.signal);
      if (this.current !== current) return;
    } catch (error) {
      if (this.current !== current || this.host.denied(error)) return;
      this.writeError(current, operation, error);
      this.finish(current);
      return;
    }
    current.step = { kind: "receipt", jobId };
    await this.checkReceipt(current, jobId);
  }

  private writeError(current: Deletion, operation: DeletionOperation, error: unknown): void {
    const failure = error instanceof RecordsError ? error : null;
    if (failure?.status === 409) {
      current.step = { kind: "conflict" };
      current.message = "记录版本已有变化。删除原因已保留，请读取当前版本。";
      return;
    }
    if (current.step.kind === "retry" || failure?.uncertain) {
      current.step = { kind: "retry", operation };
      current.message = "删除结果尚未核对，请重试原请求。";
      return;
    }
    if (failure?.status === 422) {
      this.reasonFeedback("请核对删除原因。");
      this.reason.focus();
    }
    current.message =
      failure?.status === 429 ? "请求较频繁，请稍后再试。" : "暂时无法提交删除，请重试。";
  }

  private async readCurrent(): Promise<void> {
    const current = this.current;
    if (!current || current.busy || current.step.kind !== "conflict") return;
    this.start(current, "正在读取当前版本…");
    try {
      const record = await readRecord(current.record, current.controller.signal);
      if (this.current !== current) return;
      current.record = record;
      current.step = { kind: "confirm" };
      current.message = `已读取版本 ${record.revision}。请核对记录，再决定是否删除。`;
    } catch (error) {
      if (this.current !== current || this.host.denied(error)) return;
      current.message = "暂时无法读取当前版本，请重试。";
    } finally {
      this.finish(current);
    }
  }

  private async checkReceipt(current: Deletion, jobId: string): Promise<void> {
    this.start(current, "删除请求已受理，正在核对结果…");
    try {
      await verifyRecordDeletion(
        jobId,
        current.record,
        current.requesterId,
        current.controller.signal,
      );
      if (this.current === current) this.host.deleted();
    } catch (error) {
      if (this.current !== current || this.host.denied(error)) return;
      current.message = "暂时无法核对删除结果，请重新读取删除任务。";
    } finally {
      this.finish(current);
    }
  }

  private draw(): void {
    const current = this.current;
    const step = current?.step.kind;
    const busy = current?.busy ?? false;
    const canCancel = step === "confirm" || step === "conflict";
    this.panel.hidden = !current;
    this.confirmed.textContent = current?.record.confirmedText ?? "";
    this.metadata.textContent = current
      ? [...recordMetadata(current.record, current.dates), `版本 ${current.record.revision}`].join(
          " · ",
        )
      : "";
    this.reason.readOnly = busy || !canCancel;
    this.cancel.textContent = canCancel ? "取消" : "关闭详情";
    this.cancel.disabled = busy && step !== "conflict";
    this.confirm.hidden = step !== "confirm";
    this.confirm.disabled = busy;
    this.review.hidden = step !== "conflict";
    this.review.disabled = busy;
    this.retry.hidden = step !== "retry";
    this.retry.disabled = busy;
    this.readJob.hidden = step !== "receipt";
    this.readJob.disabled = busy;
    notice(this.status, current?.message ?? "");
  }
}
