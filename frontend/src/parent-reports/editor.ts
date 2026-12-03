import {
  normalizeObservation,
  observationLength,
  textLimit,
  type FamilyObservation,
  type FieldIssues,
  type ObservationInput,
  type ObservationTarget,
} from "./contracts.ts";
import { control } from "./view.ts";

export interface Conflict {
  readonly reportedRevision: number | null;
  current: FamilyObservation | null;
}

export interface EditorState {
  target: ObservationTarget | null;
  input: ObservationInput;
  issues: FieldIssues;
  notice: string;
  busy: "save" | "review" | null;
  uncertain: boolean;
  conflict: Conflict | null;
}

interface Actions {
  readonly changed: (input: ObservationInput) => void;
  readonly cancel: () => void;
  readonly save: () => void;
  readonly review: () => void;
  readonly confirm: () => void;
  readonly refresh: () => void;
}

export class EditorView {
  private readonly dialog = control("dialog", HTMLDialogElement);
  private readonly form = control("form", HTMLFormElement);
  private readonly heading = control("dialog-title", HTMLHeadingElement);
  private readonly child = control("editor-child", HTMLParagraphElement);
  private readonly date = control("date", HTMLInputElement);
  private readonly dateHelp = control("date-help", HTMLParagraphElement);
  private readonly text = control("text", HTMLTextAreaElement);
  private readonly count = control("count", HTMLParagraphElement);
  private readonly dateError = control("date-error", HTMLParagraphElement);
  private readonly textError = control("text-error", HTMLParagraphElement);
  private readonly notice = control("form-status", HTMLParagraphElement);
  private readonly conflict = control("conflict", HTMLElement);
  private readonly conflictTitle = control("conflict-title", HTMLHeadingElement);
  private readonly conflictNote = control("conflict-note", HTMLParagraphElement);
  private readonly current = control("current", HTMLDivElement);
  private readonly currentRevision = control("current-revision", HTMLParagraphElement);
  private readonly currentDate = control("current-date", HTMLTimeElement);
  private readonly currentText = control("current-text", HTMLParagraphElement);
  private readonly cancel = control("cancel", HTMLButtonElement);
  private readonly save = control("save", HTMLButtonElement);
  private readonly readRevision = control("read-revision", HTMLButtonElement);
  private readonly confirm = control("confirm-revision", HTMLButtonElement);
  private readonly refresh = control("refresh-draft", HTMLButtonElement);

  constructor(actions: Actions) {
    this.form.addEventListener("input", () =>
      actions.changed({ date: this.date.value, text: this.text.value }),
    );
    this.form.addEventListener("submit", (event) => {
      event.preventDefault();
      actions.save();
    });
    this.dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      actions.cancel();
    });
    this.cancel.addEventListener("click", actions.cancel);
    this.readRevision.addEventListener("click", actions.review);
    this.confirm.addEventListener("click", actions.confirm);
    this.refresh.addEventListener("click", actions.refresh);
  }

  open(state: EditorState, childName: string, today: string): void {
    this.heading.textContent = state.target ? "修订家庭观察" : "新增家庭观察";
    this.child.textContent = childName;
    this.date.max = today;
    this.dateHelp.textContent = `家庭今天 ${today}`;
    this.update(state);
    this.dialog.showModal();
    this.heading.focus();
  }

  close(): void {
    this.dialog.close();
    this.form.reset();
    this.date.removeAttribute("max");
    for (const field of [
      this.child,
      this.dateHelp,
      this.count,
      this.dateError,
      this.textError,
      this.notice,
    ]) {
      field.textContent = "";
    }
    this.showConflict(null, null, false);
  }

  update(state: EditorState): void {
    if (this.date.value !== state.input.date) this.date.value = state.input.date;
    if (this.text.value !== state.input.text) this.text.value = state.input.text;
    this.count.textContent = `${observationLength(state.input.text)} / ${textLimit} 个字符`;
    this.dateError.textContent = state.issues.date ?? "";
    this.textError.textContent = state.issues.text ?? "";
    this.date.setAttribute("aria-invalid", String(!!state.issues.date));
    this.text.setAttribute("aria-invalid", String(!!state.issues.text));
    this.notice.textContent = state.notice;
    this.date.readOnly = this.text.readOnly = state.busy === "save" || state.uncertain;
    this.cancel.disabled = state.busy === "save";
    this.refresh.disabled = !!state.busy;
    this.save.hidden = !!state.conflict;
    this.save.disabled = !!state.busy;
    this.save.textContent = state.uncertain ? "重试本次保存" : state.target ? "保存修订" : "保存";
    this.showConflict(state.conflict, state.input, state.busy === "review");
  }

  focusIssue(issues: FieldIssues): void {
    if (issues.date) this.date.focus();
    else if (issues.text) this.text.focus();
    else this.save.focus();
  }

  focusReview(): void {
    this.conflictTitle.focus();
  }

  focusText(): void {
    this.text.focus();
  }

  private showConflict(
    conflict: Conflict | null,
    input: ObservationInput | null,
    loading: boolean,
  ): void {
    const latest = conflict?.current;
    this.conflict.hidden = !conflict;
    this.conflictNote.textContent = !conflict
      ? ""
      : !latest && conflict.reportedRevision
        ? `服务端已更新至第 ${conflict.reportedRevision} 版。你的草稿已保留。`
        : "服务端记录已更新。你的草稿已保留，请核对服务端日期和内容。";
    if (latest && input) {
      const fields = [];
      if (latest.date !== input.date) fields.push("日期");
      if (latest.text !== normalizeObservation(input.text)) fields.push("内容");
      this.conflictNote.textContent = fields.length
        ? `服务端与草稿的${fields.join("和")}有差异。`
        : "草稿的日期和内容与当前版本一致。";
    }
    this.current.hidden = !latest;
    this.currentRevision.textContent = latest ? `当前第 ${latest.revision} 版` : "";
    this.currentDate.dateTime = this.currentDate.textContent = latest?.date ?? "";
    this.currentText.textContent = latest?.text ?? "";
    this.readRevision.hidden = !conflict || !!latest;
    this.readRevision.disabled = loading;
    this.confirm.hidden = !latest;
  }
}
