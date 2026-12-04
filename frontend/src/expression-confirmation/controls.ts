import type { Confirmed, Draft, ExpressionCandidate, Session } from "../state.ts";
import { confirmDraft } from "../state.ts";
import { elements, notify } from "../view.ts";
import { mountReviewLayout } from "./review.ts";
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
  readonly onCandidate: (candidate: ExpressionCandidate) => void;
  readonly onSaved: (saved: Confirmed) => void;
  readonly onReload: (draft: Draft) => void;
}

export class ConfirmationControls {
  private readonly workspace = new ConfirmationWorkspace();
  private readonly reload = document.querySelector<HTMLButtonElement>("#review-reload")!;
  private readonly options = document.createElement("fieldset");
  private readonly title: HTMLElement;
  private choices: readonly ExpressionCandidate[] | undefined;
  private request: AbortController | null = null;
  private conflict = false;

  constructor(private readonly host: ReviewHost) {
    this.options.className = "expression-panel expression-candidates";
    this.options.hidden = true;
    this.title = mountReviewLayout(this.options);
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
    if (draft.screen === "review") {
      const title =
        draft.source === "recognition" || draft.source === "example"
          ? "我听到你想说"
          : "核对你想说的话";
      if (this.title.textContent !== title) this.title.textContent = title;
    }
    const text = normalizeExpression(elements.draft.value);
    const allowed = draft.screen === "review" && this.host.allows(draft);
    const uncertain =
      draft.screen === "review" &&
      (draft.candidates?.length ?? 0) > 1 &&
      !draft.selectedCandidateId;
    elements.confirm.disabled =
      !allowed ||
      uncertain ||
      !text ||
      [...text].length > 500 ||
      this.request !== null ||
      this.conflict;
    elements.confirm.setAttribute(
      "aria-busy",
      String(this.request !== null && draft.screen === "review"),
    );
    elements.modifyDraft.disabled = !allowed || this.request !== null;
    this.reload.hidden = draft.screen !== "review" || !this.conflict;
    this.reload.disabled = !allowed || this.request !== null;
    this.renderChoices(draft, allowed);
  }

  private renderChoices(session: Session, allowed: boolean): void {
    const candidates = session.screen === "review" ? session.candidates : undefined;
    this.options.hidden = !candidates || candidates.length <= 1;
    this.options.disabled = !allowed || this.request !== null;
    if (this.choices !== candidates) {
      this.choices = candidates;
      this.options.replaceChildren();
      if (this.options.hidden || !candidates) return;
      const title = document.createElement("legend");
      title.textContent = "选一句符合你意思的话";
      const none = document.createElement("button");
      none.type = "button";
      none.className = "expression-secondary";
      none.textContent = "都不合适，修改文字";
      none.addEventListener("click", () => elements.modifyDraft.click());
      this.options.append(
        title,
        ...candidates.map((candidate) => {
          const label = document.createElement("label");
          const input = document.createElement("input");
          input.type = "radio";
          input.name = "expression-candidate";
          input.value = candidate.candidateId;
          input.addEventListener("change", () => {
            if (input.checked && !this.options.disabled) this.host.onCandidate(candidate);
          });
          label.append(input, candidate.text);
          return label;
        }),
        none,
      );
    }
    if (session.screen !== "review") return;
    for (const input of this.options.querySelectorAll("input")) {
      input.checked = input.value === session.selectedCandidateId;
    }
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
        const candidate = draft.candidates?.find(
          (choice) =>
            choice.candidateId === draft.selectedCandidateId &&
            normalizeExpression(choice.text) === normalizeExpression(value),
        );
        const saved = await this.workspace.submit(
          draft,
          value,
          context,
          request.signal,
          candidate?.candidateId ?? null,
        );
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
