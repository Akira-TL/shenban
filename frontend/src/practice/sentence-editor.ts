import { control } from "../training-delivery/page.ts";
import type { PracticeItem, WordBlock } from "./api/catalog.ts";

interface Draft {
  order: WordBlock[];
  readonly undo: WordBlock[][];
  edited: boolean;
}

function button(text: string, action: () => void, label?: string): HTMLButtonElement {
  const element = document.createElement("button");
  element.type = "button";
  element.className = "delivery-button";
  element.textContent = text;
  if (label) element.setAttribute("aria-label", label);
  element.addEventListener("click", action);
  return element;
}

export class SentenceEditor {
  private readonly panel = control("practice-sentence", HTMLElement);
  private readonly pool = control("practice-sentence-pool", HTMLDivElement);
  private readonly selected = control("practice-sentence-order", HTMLOListElement);
  private readonly summary = control("practice-sentence-text", HTMLParagraphElement);
  private readonly notice = control("practice-sentence-message", HTMLParagraphElement);
  private readonly undo = control("practice-sentence-undo", HTMLButtonElement);
  private readonly clear = control("practice-sentence-clear", HTMLButtonElement);
  private readonly listen = control("practice-sentence-listen", HTMLButtonElement);
  private readonly confirm = control("practice-sentence-confirm", HTMLButtonElement);
  private readonly drafts = new Map<string, Draft>();
  private draft: Draft | null = null;
  private blocks: readonly WordBlock[] = [];
  private utterance: SpeechSynthesisUtterance | null = null;
  private enabled = false;

  constructor(
    signal: AbortSignal,
    private readonly stopOtherMedia: () => void,
    private readonly onPlaybackChange: () => void,
    confirmAnswer: (blockIds: readonly string[]) => void,
  ) {
    const events = { signal };
    this.undo.addEventListener("click", () => this.restore(), events);
    this.clear.addEventListener("click", () => this.change([]), events);
    this.listen.addEventListener("click", () => this.preview(), events);
    this.confirm.addEventListener(
      "click",
      () => {
        if (!this.enabled || !this.text) return;
        if ([...this.text].length > 2000) {
          this.notice.textContent = "请缩短本次拼好的句子。";
          return;
        }
        this.stop();
        confirmAnswer(this.blockIds);
      },
      events,
    );
  }

  get playing(): boolean {
    return this.utterance !== null;
  }

  get blockIds(): readonly string[] {
    return this.draft?.order.map((block) => block.blockId) ?? [];
  }

  private get text(): string {
    return (
      this.draft?.order
        .map((entry) => entry.text)
        .join("")
        .trim() ?? ""
    );
  }

  show(item: PracticeItem, savedBlockIds?: readonly string[]): void {
    this.stop();
    this.notice.textContent = "";
    this.blocks = item.kind === "sentence" ? (item.wordBlocks ?? []) : [];
    this.draft = null;
    if (this.blocks.length) {
      const draft = this.drafts.get(item.itemId) ?? { order: [], undo: [], edited: false };
      if (savedBlockIds?.length) this.restoreSavedOrder(draft, savedBlockIds);
      this.drafts.set(item.itemId, draft);
      this.draft = draft;
    }
    this.panel.hidden = this.draft === null;
    this.render();
  }

  update(enabled: boolean): void {
    this.enabled = enabled;
    for (const control of this.panel.querySelectorAll("button")) {
      control.disabled = !enabled || control.dataset.available === "false";
    }
    this.undo.disabled = !enabled || !this.draft?.undo.length;
    this.clear.disabled = this.confirm.disabled = !enabled || !this.text;
    this.listen.disabled = !enabled || !this.text || !("speechSynthesis" in window);
    this.listen.textContent = this.playing ? "停止试听" : "试听拼好的句子";
  }

  stop(): void {
    if (!this.utterance) return;
    this.utterance = null;
    window.speechSynthesis.cancel();
    this.notice.textContent = "";
  }

  private restoreSavedOrder(draft: Draft, blockIds: readonly string[]): void {
    const available = new Map(this.blocks.map((block) => [block.blockId.toLowerCase(), block]));
    const order: WordBlock[] = [];
    for (const blockId of blockIds) {
      const id = blockId.toLowerCase();
      const block = available.get(id);
      if (!block) return;
      order.push(block);
      available.delete(id);
    }
    if (
      order.length === draft.order.length &&
      order.every((block, index) => block.blockId === draft.order[index]?.blockId)
    ) {
      draft.edited = false;
    } else if (!draft.edited) {
      draft.order = order;
      draft.undo.length = 0;
    }
  }

  private change(order: WordBlock[], focus?: string): void {
    const draft = this.draft;
    if (!this.enabled || !draft) return;
    this.stopForEdit();
    draft.undo.push(draft.order);
    draft.order = order;
    draft.edited = true;
    this.render();
    if (focus) {
      const target = this.panel.querySelector<HTMLButtonElement>(`[data-edit="${focus}"]`);
      if (target?.disabled === false) target.focus();
      else this.undo.focus();
    }
  }

  private stopForEdit(): void {
    if (!this.playing) return;
    this.stop();
    this.onPlaybackChange();
  }

  private restore(): void {
    const draft = this.draft;
    if (!this.enabled || !draft) return;
    const order = draft.undo.pop();
    if (!order) return;
    this.stopForEdit();
    draft.order = order;
    draft.edited = true;
    this.render();
    if (this.undo.disabled) this.pool.querySelector("button")?.focus();
  }

  private move(index: number, direction: -1 | 1, id: string): void {
    const order = this.draft?.order.slice();
    const position = index + direction;
    const current = order?.[index];
    const adjacent = order?.[position];
    if (!order || !current || !adjacent) return;
    order[index] = adjacent;
    order[position] = current;
    this.change(order, `${id}-${direction === -1 ? "left" : "right"}`);
  }

  private render(): void {
    const order = this.draft?.order ?? [];
    const visible = new Set(order.map((item) => item.blockId));
    this.summary.textContent = this.text || "点选词块开始拼句子。";
    this.pool.replaceChildren(
      ...this.blocks
        .filter((item) => !visible.has(item.blockId))
        .map((item) => {
          const add = button(item.text, () =>
            this.change([...order, item], `${item.blockId}-remove`),
          );
          add.dataset.edit = item.blockId;
          return add;
        }),
    );
    this.selected.replaceChildren(
      ...order.map((item, index) => {
        const row = document.createElement("li");
        const left = button(
          "←",
          () => this.move(index, -1, item.blockId),
          `将“${item.text}”向前移`,
        );
        const right = button(
          "→",
          () => this.move(index, 1, item.blockId),
          `将“${item.text}”向后移`,
        );
        const remove = button(
          "移除",
          () =>
            this.change(
              order.filter((entry) => entry.blockId !== item.blockId),
              item.blockId,
            ),
          `移除“${item.text}”`,
        );
        left.dataset.available = String(index > 0);
        right.dataset.available = String(index + 1 < order.length);
        left.dataset.edit = `${item.blockId}-left`;
        right.dataset.edit = `${item.blockId}-right`;
        remove.dataset.edit = `${item.blockId}-remove`;
        row.append(item.text, left, right, remove);
        return row;
      }),
    );
    this.update(this.enabled);
  }

  private preview(): void {
    if (!this.enabled || !this.text || !("speechSynthesis" in window)) return;
    if (this.playing) {
      this.stop();
      this.onPlaybackChange();
      return;
    }
    this.stopOtherMedia();
    const voice = window.speechSynthesis
      .getVoices()
      .find((entry) => entry.localService && /^zh(?:[-_]|$)/i.test(entry.lang));
    if (!voice) {
      this.notice.textContent = "这台设备暂时没有可用的本地普通话音色。";
      this.onPlaybackChange();
      return;
    }
    const utterance = new SpeechSynthesisUtterance(this.text);
    utterance.voice = voice;
    utterance.lang = voice.lang;
    this.utterance = utterance;
    const finish = (message: string) => {
      if (this.utterance !== utterance) return;
      this.utterance = null;
      this.notice.textContent = message;
      this.onPlaybackChange();
    };
    utterance.onstart = () => {
      if (utterance === this.utterance) this.notice.textContent = "正在试听拼好的句子。";
    };
    utterance.onend = () => finish("");
    utterance.onerror = () => finish("这次没有播出，可以重试。");
    this.notice.textContent = "正在打开本地音色…";
    try {
      window.speechSynthesis.speak(utterance);
    } catch {
      finish("这次没有播出，可以重试。");
    }
    this.onPlaybackChange();
  }
}
