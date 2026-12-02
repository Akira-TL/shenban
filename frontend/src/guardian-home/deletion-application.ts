import { MemberInvitationError } from "../member-invitations/http.ts";
import {
  deletionAvailability,
  findDeletion,
  latestDeletion,
  submitDeletion,
  verifyDeletion,
} from "./deletion-application-api.ts";
import type { DeletionJob, RequestScope } from "./deletion-application-api.ts";
import type { ResourceType } from "./deletion-preview.ts";

type Context = Omit<RequestScope, "resourceTypes">;

export interface DeletionApplicationControls {
  readonly region: HTMLElement;
  readonly form: HTMLFormElement;
  readonly reason: HTMLInputElement;
  readonly credential: HTMLInputElement;
  readonly confirm: HTMLInputElement;
  readonly submit: HTMLButtonElement;
  readonly receipt: HTMLParagraphElement;
  readonly refresh: HTMLButtonElement;
  readonly message: HTMLParagraphElement;
}

export class DeletionApplication {
  private context: Context | null = null;
  private selection: RequestScope | null = null;
  private supported: readonly ResourceType[] = [];
  private current: DeletionJob | null = null;
  private pending: string | null = null;
  private action: AbortController | null = null;

  constructor(
    private readonly ui: DeletionApplicationControls,
    private readonly clearPreview: () => void,
  ) {
    ui.form.addEventListener("input", () => this.render());
    ui.form.addEventListener("submit", (event) => {
      event.preventDefault();
      void this.apply();
    });
    ui.refresh.addEventListener("click", () => void this.refresh());
  }

  bind(context: Context | null): void {
    this.action?.abort();
    this.action = null;
    this.context = context;
    this.selection = null;
    this.supported = [];
    this.current = null;
    this.pending = null;
    this.ui.form.reset();
    this.message("");
    this.render();
    if (context) void this.refresh();
  }

  select(resourceTypes: readonly ResourceType[] | null): void {
    this.selection = this.context && resourceTypes ? { ...this.context, resourceTypes } : null;
    this.ui.form.reset();
    this.render();
  }

  private message(value: string): void {
    this.ui.message.textContent = value;
  }

  private render(): void {
    const applicable = this.selection?.resourceTypes.every((scope) =>
      this.supported.includes(scope),
    );
    const canApply =
      applicable && !this.pending && !["queued", "failed"].includes(this.current?.status ?? "");
    this.ui.form.hidden = !canApply;
    this.ui.submit.disabled =
      this.action !== null ||
      !canApply ||
      !this.ui.confirm.checked ||
      !this.ui.reason.value.trim() ||
      !this.ui.credential.validity.valid ||
      !this.ui.credential.value;
    this.ui.refresh.hidden = !(this.current || this.pending || this.ui.message.textContent);
    this.ui.refresh.disabled = this.action !== null;
    this.ui.refresh.textContent = this.pending ? "查回本次申请" : "查询处置回执";
    this.ui.region.hidden = !this.context || (this.ui.form.hidden && this.ui.refresh.hidden);
    this.ui.receipt.hidden = !this.current;
    const job = this.current;
    if (!job) this.ui.receipt.textContent = "";
    else if (job.status === "queued") this.ui.receipt.textContent = "申请已受理，等待服务端处置。";
    else if (job.result) {
      const { expressionRecords, expressionExports } = job.result;
      this.ui.receipt.textContent = `处置完成。已删除 ${expressionRecords} 条表达记录，已清理 ${expressionExports} 份相关导出。`;
    } else this.ui.receipt.textContent = "处置失败，受影响资料仍不可访问。";
  }

  private active(action: AbortController): boolean {
    return this.action === action && !action.signal.aborted;
  }

  private async refresh(): Promise<void> {
    const context = this.context;
    if (!context || this.action) return;
    const action = new AbortController();
    this.action = action;
    this.render();
    try {
      const current = this.pending
        ? await findDeletion(context.childId, this.pending, action.signal)
        : await latestDeletion(context.childId, action.signal);
      const availability = await deletionAvailability(context.childId, action.signal);
      if (!this.active(action)) return;
      this.current = current;
      this.supported = availability.resourceTypes;
      this.pending = null;
      if (current) this.clearPreview();
      this.message("");
    } catch (error) {
      if (this.active(action))
        this.message(
          this.pending && error instanceof MemberInvitationError && error.status === 404
            ? "暂未查到本次申请，可继续查询。"
            : "暂时无法核对处置回执，可重新查询。",
        );
    } finally {
      if (this.active(action)) {
        this.action = null;
        this.render();
      }
    }
  }

  private async apply(): Promise<void> {
    const scope = this.selection;
    if (!scope || this.action || this.ui.form.hidden || this.ui.submit.disabled) return;
    const reason = this.ui.reason.value.trim();
    const credential = this.ui.credential.value;
    this.ui.credential.value = "";
    this.ui.confirm.checked = false;
    const action = new AbortController();
    this.action = action;
    this.message("正在核验并提交申请…");
    this.render();
    try {
      const proof = await verifyDeletion(scope, credential, action.signal);
      if (!this.active(action)) return;
      if (this.selection !== scope) {
        this.message("资料范围已变化，请重新核对。");
        return;
      }
      const operationId = crypto.randomUUID();
      this.pending = operationId;
      const job = await submitDeletion(scope, reason, proof, operationId, action.signal);
      if (!this.active(action)) return;
      this.current = job;
      this.pending = null;
      this.clearPreview();
      this.message("");
    } catch (error) {
      if (!this.active(action)) return;
      if (error instanceof MemberInvitationError && error.kind === "http" && !error.outcomeUnknown)
        this.pending = null;
      this.message(
        this.pending
          ? "提交结果待核对，请查询原申请。"
          : "本次未能受理，请重新核对所选资料和一次性凭证。",
      );
    } finally {
      if (this.active(action)) {
        this.action = null;
        this.render();
      }
    }
  }
}
