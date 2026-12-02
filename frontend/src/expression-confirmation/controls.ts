import type { Confirmed, Draft, Session } from "../state.ts";
import { confirmDraft } from "../state.ts";
import { elements, notify } from "../view.ts";
import {
  ConfirmationWorkspace,
  confirmationError,
  normalizeExpression,
  type ConfirmationContext,
} from "./workspace.ts";
import "./style.css";

interface ReviewHost {
  readonly session: () => Session;
  readonly context: () => ConfirmationContext | null;
  readonly local: () => boolean;
  readonly allows: (draft: Draft) => boolean;
  readonly onSaved: (saved: Confirmed) => void;
  readonly onReload: (draft: Draft) => void;
}

export class ConfirmationControls {
  private readonly workspace = new ConfirmationWorkspace();
  private readonly reload = document.querySelector<HTMLButtonElement>("#review-reload")!;
  private request: AbortController | null = null;
  private conflict = false;

  constructor(private readonly host: ReviewHost) {
    elements.draft.addEventListener("input", () => this.render());
    elements.confirm.addEventListener("click", () => void this.run(false));
    this.reload.addEventListener("click", () => void this.run(true));
  }

  clear(): void {
    this.request?.abort();
    this.request = null;
    this.conflict = false;
    this.workspace.clear();
    this.render();
  }

  render(): void {
    const draft = this.host.session();
    const text = normalizeExpression(elements.draft.value);
    const allowed = draft.screen === "review" && this.host.allows(draft);
    elements.confirm.disabled =
      !allowed || !text || [...text].length > 500 || this.request !== null || this.conflict;
    elements.confirm.setAttribute(
      "aria-busy",
      String(this.request !== null && draft.screen === "review"),
    );
    elements.draft.readOnly = this.request !== null;
    this.reload.hidden = draft.screen !== "review" || !this.conflict;
    this.reload.disabled = !allowed || this.request !== null;
  }

  private async run(reload: boolean): Promise<void> {
    const draft = this.host.session();
    if (draft.screen !== "review" || !this.host.allows(draft) || this.request) return;
    if ((!reload && elements.confirm.disabled) || (reload && !this.conflict)) return;
    const value = elements.draft.value;
    if (this.host.local() && !reload) {
      try {
        this.host.onSaved(confirmDraft({ ...draft, text: normalizeExpression(value) }));
      } catch (error: unknown) {
        notify(confirmationError(error).message);
      }
      return;
    }
    const context = this.host.context();
    if (!context) return;
    const request = new AbortController();
    const active = () => {
      const current = this.host.context();
      return (
        this.request === request &&
        this.host.session() === draft &&
        this.host.allows(draft) &&
        current?.sessionId === context.sessionId &&
        current.childId === context.childId
      );
    };
    this.request = request;
    this.render();
    notify(reload ? "正在读取服务器版本…" : "正在确认这句话…");
    try {
      if (reload) {
        const updated = await this.workspace.reload(
          { ...draft, text: value },
          context,
          request.signal,
        );
        if (!active()) return;
        this.conflict = false;
        this.host.onReload(updated);
        notify("已读取当前版本。请先核对这句话。");
      } else {
        const saved = await this.workspace.submit(draft, value, context, request.signal);
        if (!active()) return;
        this.conflict = false;
        this.host.onSaved({
          ...draft,
          screen: "show",
          text: saved.text,
          receipt: saved.receipt,
          expressionSessionId: saved.expressionSessionId,
          expressionRevision: saved.receipt.confirmedRevision,
        });
      }
    } catch (error: unknown) {
      if (!active()) return;
      const problem = confirmationError(error);
      this.conflict = this.conflict || problem.conflict;
      notify(problem.message);
      if (problem.conflict) this.reload.hidden = false;
    } finally {
      if (this.request === request) {
        this.request = null;
        this.render();
      }
    }
  }
}
