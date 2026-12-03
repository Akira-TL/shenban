import { AccountError, restoreSession } from "../account/api.ts";
import type { IdentityResponse } from "../account/contracts.ts";
import { PlanError } from "./api.ts";
import { weekdays } from "./contracts.ts";
import type { Plan, Scope } from "./contracts.ts";
import { control, sameSession, statusText } from "./navigation.ts";
import { nextPlanDay, planDelivery, previewPublication, publishPlan } from "./publication-api.ts";
import type {
  DeliveryReceipt,
  PublicationReceipt,
  PublishOperation,
  ServerPreview,
} from "./publication-api.ts";

export interface PublicationView {
  readonly scope: Scope;
  readonly plan: Plan;
  readonly session: IdentityResponse;
  readonly signal: AbortSignal;
  readonly today: string;
  readonly writable: boolean;
  readonly dirty: boolean;
}

interface PublishedPointer {
  readonly planVersionId: string;
  readonly deliveryId: string;
  readonly version: number;
}

const deliveryMessages: Readonly<Record<DeliveryReceipt["state"], string>> = {
  pending: "正在等待站内投递",
  delivered: "已入儿童任务列表，等待儿童端确认",
  acknowledged: "儿童端已确认接收",
  failed: "站内投递失败，等待服务处理",
};

function losesAccess(error: unknown): boolean {
  return (
    (error instanceof PlanError || error instanceof AccountError) &&
    [401, 403, 404, 410].includes(error.status)
  );
}

export class PublicationPanel {
  private readonly open = control("plan-publish", HTMLButtonElement);
  private readonly dialog = control("plan-publish-dialog", HTMLDialogElement);
  private readonly review = control("plan-publish-review", HTMLElement);
  private readonly dates = control("plan-publish-dates", HTMLElement);
  private readonly day = control("plan-publish-day", HTMLSelectElement);
  private readonly confirm = control("plan-publish-confirm", HTMLButtonElement);
  private readonly message = control("plan-publish-message", HTMLElement);
  private readonly status = control("plan-publication-status", HTMLElement);
  private readonly statusMessage = control("plan-publication-message", HTMLElement);
  private readonly refresh = control("plan-delivery-refresh", HTMLButtonElement);
  private reading: AbortController | null = null;
  private receiptRead: AbortController | null = null;
  private ready: ServerPreview | null = null;
  private pending: PublishOperation | null = null;
  private sending = false;
  private completion: {
    readonly draftVersionId: string;
    readonly receipt: PublicationReceipt;
  } | null = null;

  constructor(
    private readonly context: () => PublicationView | null,
    private readonly committed: (receipt: PublicationReceipt, view: PublicationView) => void,
    private readonly inaccessible: (error: unknown) => void,
  ) {
    this.open.addEventListener("click", () => this.show());
    this.day.addEventListener("change", () => void this.load(this.day.value));
    this.confirm.addEventListener("click", () => void this.submit());
    control("plan-publish-close", HTMLButtonElement).addEventListener("click", () =>
      this.dialog.close(),
    );
    this.dialog.addEventListener("close", () => {
      if (this.sending) return;
      this.reading?.abort();
      this.reading = null;
      this.ready = null;
    });
    this.refresh.addEventListener("click", () => void this.readDelivery());
  }

  controls(): void {
    const view = this.context();
    this.open.hidden = view === null || view.plan.status !== "draft" || !view.writable;
    this.open.disabled =
      view === null ||
      view.dirty ||
      this.sending ||
      this.completion?.draftVersionId === view.plan.planVersionId;
  }

  selected(): void {
    if (this.pending && this.pending.preview.draftVersionId !== this.context()?.plan.planVersionId)
      this.pending = null;
    this.controls();
    this.receiptRead?.abort();
    this.receiptRead = null;
    this.status.hidden = true;
    this.statusMessage.textContent = "";
    if (this.pointer(this.context())) void this.readDelivery();
  }

  clear(): void {
    this.reading?.abort();
    this.receiptRead?.abort();
    this.reading = this.receiptRead = null;
    this.ready = this.pending = this.completion = null;
    this.sending = false;
    if (this.dialog.open) this.dialog.close();
    this.status.hidden = true;
    this.statusMessage.textContent = this.message.textContent = "";
    this.review.hidden = true;
    this.dates.hidden = true;
    control("plan-publish-subject", HTMLElement).textContent = "";
    control("plan-publish-tasks", HTMLElement).replaceChildren();
    this.day.replaceChildren();
    this.controls();
  }

  private current(view: PublicationView): boolean {
    const present = this.context();
    return (
      present !== null &&
      present.signal === view.signal &&
      present.plan.planVersionId === view.plan.planVersionId &&
      !view.signal.aborted
    );
  }

  private show(): void {
    const view = this.context();
    if (!view || this.open.disabled || this.open.hidden) return;
    this.dialog.showModal();
    if (this.pending) this.draw(this.pending.preview, "发布结果待核对，请重试原提交。");
    else {
      this.day.replaceChildren();
      this.dates.hidden = true;
      void this.load();
    }
  }

  private async load(day?: string): Promise<void> {
    const view = this.context();
    if (!view || this.sending || this.pending) return;
    this.reading?.abort();
    const request = new AbortController();
    this.reading = request;
    this.ready = null;
    this.review.hidden = true;
    this.message.textContent = "正在核对将要发布的版本与任务…";
    this.confirm.disabled = this.day.disabled = true;
    try {
      const valid = await previewPublication(
        view.scope,
        view.plan,
        AbortSignal.any([request.signal, view.signal]),
        day,
      );
      if (this.reading !== request || !this.current(view)) return;
      this.ready = valid;
      this.draw(valid);
    } catch (error) {
      if (this.reading !== request || !this.current(view)) return;
      if (losesAccess(error)) {
        this.inaccessible(error);
        return;
      }
      this.message.textContent = statusText(error);
      if (error instanceof PlanError && error.status === 422 && !this.day.options.length) {
        this.selectDate(view.today, nextPlanDay(view.today));
      } else {
        this.day.disabled = this.day.options.length < 2;
      }
    }
  }

  private draw(preview: ServerPreview, note = ""): void {
    control("plan-publish-subject", HTMLElement).textContent =
      `${preview.nickname} · 第 ${preview.nextVersion} 版`;
    this.selectDate(preview.today, preview.effectiveDate, preview.allowedEffectiveDates);
    control("plan-publish-range", HTMLElement).textContent =
      `${preview.coverageStart} 至 ${preview.coverageEnd} · ${preview.timezone}`;
    control("plan-publish-load", HTMLElement).textContent =
      `每周预计 ${preview.weeklyMinutes} 分钟`;
    control("plan-publish-tasks", HTMLElement).replaceChildren(
      ...preview.tasks.map((task) => {
        const item = document.createElement("li");
        const days = weekdays.filter((_, index) => task.weekdayMask & (1 << index)).join("、");
        item.textContent = `${task.name} · ${days} · 每天 ${task.minutesPerDay} 分钟`;
        return item;
      }),
    );
    this.review.hidden = false;
    this.message.textContent = note;
    this.confirm.textContent = this.pending ? "重试原发布" : "确认发布";
    this.confirm.disabled = false;
  }

  private selectDate(today: string, chosen: string, approved?: readonly string[]): void {
    const dates = approved ?? [today, nextPlanDay(today)];
    this.day.replaceChildren(
      ...dates.map((day) => new Option(`${day === today ? "今天" : "下一日"} · ${day}`, day)),
    );
    this.day.value = chosen;
    this.day.disabled = this.pending !== null || dates.length < 2;
    this.dates.hidden = false;
  }

  private async submit(): Promise<void> {
    const view = this.context();
    if (!view || !view.writable || view.dirty || this.sending || (!this.ready && !this.pending))
      return;
    const operation =
      this.pending ?? (this.ready && { operationId: crypto.randomUUID(), preview: this.ready });
    if (!operation) return;
    this.pending = operation;
    this.sending = true;
    this.controls();
    this.confirm.disabled = this.day.disabled = true;
    this.message.textContent = "正在发布经确认的版本…";
    let refreshPreview = false;
    try {
      const session = await restoreSession(view.signal);
      if (!sameSession(view.session, session))
        throw new PlanError("账号会话已变化，请重新核对。", 401);
      const saved = await publishPlan(view.scope, operation, session.meta.csrfToken, view.signal);
      if (!this.current(view)) return;
      this.pending = this.ready = null;
      this.completion = { draftVersionId: view.plan.planVersionId, receipt: saved };
      if (this.dialog.open) this.dialog.close();
      this.committed(saved, view);
      this.selected();
    } catch (error) {
      if (!this.current(view)) return;
      if (losesAccess(error)) {
        this.inaccessible(error);
        return;
      }
      const status = error instanceof PlanError ? error.status : 0;
      if (status >= 400 && status < 500 && status !== 429) {
        this.pending = this.ready = null;
        this.day.disabled = this.day.options.length < 2;
        this.message.textContent = statusText(error);
        if (this.dialog.open && status === 409) this.review.hidden = true;
        refreshPreview = error instanceof PlanError && error.code === "PLAN_PREVIEW_CHANGED";
      } else this.draw(operation.preview, `${statusText(error)} 可使用原提交重试。`);
    } finally {
      if (!view.signal.aborted) {
        this.sending = false;
        this.controls();
        if (refreshPreview && this.dialog.open && this.current(view)) {
          this.day.replaceChildren();
          this.dates.hidden = true;
          void this.load();
        }
      }
    }
  }

  private pointer(view: PublicationView | null): PublishedPointer | null {
    if (!view) return null;
    const { plan } = view;
    if (plan.deliveryId)
      return {
        planVersionId: plan.planVersionId,
        deliveryId: plan.deliveryId,
        version: plan.version,
      };
    return this.completion?.draftVersionId === plan.planVersionId ? this.completion.receipt : null;
  }

  private async readDelivery(): Promise<void> {
    const view = this.context();
    const selected = this.pointer(view);
    if (!view || !selected) return;
    this.receiptRead?.abort();
    const request = new AbortController();
    this.receiptRead = request;
    this.status.hidden = false;
    this.refresh.disabled = true;
    const historical = view.plan.status === "withdrawn" || view.plan.status === "superseded";
    const prefix = historical
      ? `第 ${selected.version} 版发布记录`
      : `计划第 ${selected.version} 版已发布`;
    this.statusMessage.textContent = `${prefix} · 正在核对送达状态`;
    try {
      const result = await planDelivery(
        view.scope,
        selected.deliveryId,
        selected.planVersionId,
        AbortSignal.any([request.signal, view.signal]),
      );
      if (this.receiptRead === request && this.current(view)) {
        const message =
          historical && result.state === "delivered"
            ? "已记录站内送达"
            : deliveryMessages[result.state];
        this.statusMessage.textContent = `${prefix} · ${message}`;
      }
    } catch (error) {
      if (this.receiptRead !== request || !this.current(view)) return;
      if (losesAccess(error)) this.inaccessible(error);
      else this.statusMessage.textContent = `${prefix} · 暂时无法核对送达状态`;
    } finally {
      if (this.receiptRead === request) this.refresh.disabled = false;
    }
  }
}
