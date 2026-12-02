import { MemberInvitationError } from "../member-invitations/http.ts";
import { DeletionApplication } from "./deletion-application.ts";
import type { DeletionApplicationControls } from "./deletion-application.ts";
import {
  inventoryLabels,
  isResourceType,
  readDeletionImpact,
  reviewLabels,
} from "./deletion-preview.ts";
import type { ImpactSummary, ResourceType } from "./deletion-preview.ts";

interface DeletionContext {
  readonly childId: string;
  readonly nickname: string;
  readonly csrfToken: string;
}

interface DeletionControls {
  readonly trigger: HTMLButtonElement;
  readonly dialog: HTMLDialogElement;
  readonly child: HTMLParagraphElement;
  readonly form: HTMLFormElement;
  readonly submit: HTMLButtonElement;
  readonly close: HTMLButtonElement;
  readonly message: HTMLParagraphElement;
  readonly result: HTMLElement;
  readonly inventory: HTMLDListElement;
  readonly empty: HTMLParagraphElement;
  readonly review: HTMLUListElement;
}

export class DeletionDialog {
  private context: DeletionContext | null = null;
  private reading: AbortController | null = null;
  private readonly application: DeletionApplication;

  constructor(
    private readonly ui: DeletionControls,
    private readonly refreshAccess: () => void,
    application: DeletionApplicationControls,
  ) {
    this.application = new DeletionApplication(application, () => this.clearResult());
    ui.trigger.addEventListener("click", () => {
      if (!this.context || ui.dialog.open) return;
      this.reset();
      ui.child.textContent = `当前儿童：${this.context.nickname}`;
      ui.dialog.showModal();
      this.application.bind(this.context);
    });
    ui.close.addEventListener("click", () => this.close());
    ui.dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      this.close();
    });
    ui.form.addEventListener("change", () => this.clearResult());
    ui.form.addEventListener("submit", (event) => {
      event.preventDefault();
      void this.load();
    });
  }

  bind(context: DeletionContext | null): void {
    this.context = context;
    this.ui.trigger.hidden = context === null;
    this.close();
  }

  private scopes() {
    return new FormData(this.ui.form).getAll("resourceTypes").filter(isResourceType);
  }

  private clearResult(): void {
    this.reading?.abort();
    this.reading = null;
    this.ui.form.setAttribute("aria-busy", "false");
    this.ui.submit.disabled = this.scopes().length === 0;
    this.ui.message.textContent = "";
    this.ui.result.hidden = true;
    this.ui.inventory.replaceChildren();
    this.ui.review.replaceChildren();
    this.application.select(null);
  }

  private reset(): void {
    this.application.bind(null);
    this.ui.form.reset();
    this.clearResult();
    this.ui.child.textContent = "";
  }

  private close(): void {
    this.reset();
    if (this.ui.dialog.open) this.ui.dialog.close();
  }

  private render(summary: ImpactSummary, scopes: readonly ResourceType[]): void {
    const entries = summary.inventory.filter((item) => item.count > 0);
    for (const item of entries) {
      const label = document.createElement("dt");
      label.textContent = inventoryLabels[item.resource];
      const count = document.createElement("dd");
      count.textContent = new Intl.NumberFormat("zh-CN").format(item.count);
      this.ui.inventory.append(label, count);
    }
    for (const state of summary.pendingReview) {
      const item = document.createElement("li");
      item.textContent = reviewLabels[state];
      this.ui.review.append(item);
    }
    this.ui.empty.hidden = entries.length > 0;
    this.ui.review.hidden = summary.pendingReview.length === 0;
    this.ui.result.hidden = false;
    this.ui.message.textContent = "已读取当前资料。";
    this.application.select(entries.length ? scopes : null);
  }

  private async load(): Promise<void> {
    const context = this.context;
    const scopes = this.scopes();
    if (!context || !scopes.length || this.reading || !this.ui.dialog.open) return;
    this.clearResult();
    const reading = new AbortController();
    this.reading = reading;
    this.ui.form.setAttribute("aria-busy", "true");
    this.ui.submit.disabled = true;
    this.ui.message.textContent = "正在核对资料…";
    try {
      const summary = await readDeletionImpact(
        context.childId,
        scopes,
        context.csrfToken,
        reading.signal,
      );
      if (this.reading === reading && this.ui.dialog.open) this.render(summary, scopes);
    } catch (error) {
      if (this.reading !== reading || !this.ui.dialog.open) return;
      if (error instanceof MemberInvitationError && [401, 403, 404].includes(error.status)) {
        this.bind(null);
        this.refreshAccess();
        return;
      }
      this.ui.message.textContent = "暂时无法读取影响清单，请重试。";
    } finally {
      if (this.reading === reading) {
        this.reading = null;
        this.ui.form.setAttribute("aria-busy", "false");
        this.ui.submit.disabled = false;
      }
    }
  }
}
