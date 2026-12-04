import type { Draft } from "../state.ts";
import { expressionArt, expressionBack, expressionHeader, expressionIcon } from "./stage.ts";
import { normalizeExpression } from "./workspace.ts";
import "./editor.css";

interface EditorOptions {
  readonly onAccept: (draft: Draft) => void;
  readonly onEmptyExit: () => void;
  readonly canRecord: () => boolean;
  readonly onRecord: () => void;
}

function node<K extends keyof HTMLElementTagNameMap>(tag: K, cls: string, text = "") {
  const element = document.createElement(tag);
  element.className = cls;
  element.textContent = text;
  return element;
}

function button(text: string, cls: string): HTMLButtonElement {
  const element = node("button", cls, text);
  element.type = "button";
  return element;
}

export class ExpressionEditor {
  private readonly dialog = node("dialog", "expression-stage c05-dialog");
  private readonly field = node("textarea", "c05-input");
  private readonly length = node("p", "c05-length");
  private readonly save = button("确认修改", "expression-primary");
  private readonly clearButton = button("清空", "c05-tool");
  private readonly undo = button("撤销清空", "c05-tool");
  private readonly rerecord = button("", "expression-panel c05-rerecord");
  private draft: Draft | null = null;
  private opener: HTMLElement | null = null;
  private fromHome = false;
  private paused = false;
  private beforeClear: string | null = null;

  constructor(private readonly options: EditorOptions) {
    const back = expressionBack("取消修改");
    const title = node("h2", "", "修改表达内容");
    title.id = "c05-title";

    const body = node("div", "expression-scroll c05-body");
    const card = node("div", "c05-card");
    const label = node("label", "c05-label", "你想说的话");
    const hint = node("p", "c05-hint", "修改后先确认，再进行播报");
    hint.id = "c05-hint";
    this.field.id = "c05-text";
    this.field.rows = 4;
    this.field.autocapitalize = "off";
    this.field.autocomplete = "off";
    this.field.spellcheck = false;
    this.field.placeholder = "写下你想说的话";
    this.field.setAttribute("aria-describedby", `${hint.id} c05-length`);
    this.length.id = "c05-length";
    this.length.setAttribute("aria-live", "polite");
    label.htmlFor = this.field.id;
    const edit = node("div", "c05-edit-actions");
    edit.append(this.length, this.clearButton, this.undo);
    card.append(label, this.field, hint, edit);
    const recordLabel = node("span", "c05-rerecord-copy");
    recordLabel.append(node("strong", "", "重新说一遍"), node("small", "", "原文字会先保留"));
    this.rerecord.append(expressionIcon("microphone"), recordLabel, expressionIcon("caret-right"));
    body.append(card, this.rerecord, expressionArt());

    const footer = node("footer", "expression-actions");
    footer.append(this.save);
    this.dialog.setAttribute("aria-labelledby", title.id);
    this.dialog.append(expressionHeader(title, back), body, footer);

    this.field.addEventListener("input", () => {
      this.beforeClear = null;
      this.refresh();
    });
    this.clearButton.addEventListener("click", () => {
      if (!this.dialog.open || !this.field.value) return;
      this.beforeClear = this.field.value;
      this.field.value = "";
      this.field.focus();
      this.refresh();
    });
    this.undo.addEventListener("click", () => {
      if (!this.dialog.open || this.beforeClear === null) return;
      this.field.value = this.beforeClear;
      this.beforeClear = null;
      this.field.focus();
      this.refresh();
    });
    this.save.addEventListener("click", () => this.accept());
    back.addEventListener("click", () => this.cancel());
    this.dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      this.cancel();
    });
    this.rerecord.addEventListener("click", () => {
      if (!this.dialog.open || !this.options.canRecord()) return;
      this.paused = true;
      this.dialog.close();
      this.options.onRecord();
    });
    window.visualViewport?.addEventListener("resize", () => this.resize());
    window.visualViewport?.addEventListener("scroll", () => this.resize());
  }

  get active(): boolean {
    return this.draft !== null;
  }

  get recording(): boolean {
    return this.paused;
  }

  get sceneId(): string | undefined {
    return this.draft?.sceneId;
  }

  open(draft: Draft, fromHome = false): void {
    this.clear();
    this.opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    this.draft = draft;
    this.fromHome = fromHome;
    this.field.value = draft.text;
    this.show();
  }

  resume(): boolean {
    if (!this.draft || !this.paused || document.hidden) return false;
    this.paused = false;
    this.show();
    return true;
  }

  clear(): void {
    if (this.dialog.open) this.dialog.close();
    this.field.value = "";
    this.beforeClear = null;
    this.paused = false;
    this.fromHome = false;
    this.draft = null;
    this.opener = null;
  }

  private show(): void {
    if (!this.dialog.isConnected) document.body.append(this.dialog);
    this.refresh();
    this.resize();
    this.dialog.showModal();
    this.field.focus();
  }

  private resize(): void {
    const viewport = window.visualViewport;
    if (!viewport || !this.active) return;
    this.dialog.style.setProperty("--expression-viewport", Math.round(viewport.height) + "px");
    this.dialog.style.setProperty("--expression-offset", Math.round(viewport.offsetTop) + "px");
  }

  private refresh(): void {
    const size = [...normalizeExpression(this.field.value)].length;
    this.save.disabled = size < 1 || size > 500;
    this.field.setAttribute("aria-invalid", String(size > 500));
    this.length.textContent = size > 500 ? "文字超过 500 个字，请缩短后确认" : `${size} / 500`;
    this.clearButton.disabled = !this.field.value;
    this.undo.hidden = this.beforeClear === null;
    this.rerecord.hidden = !this.options.canRecord();
  }

  private accept(): void {
    const draft = this.draft;
    if (!draft || !this.dialog.open || this.save.disabled) return;
    const text = normalizeExpression(this.field.value);
    const originalText = draft.originalText ?? (normalizeExpression(draft.text) || text);
    this.clear();
    this.options.onAccept({ ...draft, text, originalText });
  }

  private cancel(): void {
    if (!this.dialog.open) return;
    const { fromHome, opener } = this;
    this.clear();
    if (fromHome) this.options.onEmptyExit();
    else opener?.focus({ preventScroll: true });
  }
}
