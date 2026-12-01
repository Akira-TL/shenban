interface FocusPoint {
  readonly id: string;
  readonly name: string | null;
  readonly value: string | null;
  readonly start: number | null;
  readonly end: number | null;
}

export class FamilyDialog {
  private node: HTMLDialogElement | null = null;
  private cancelled: (() => void) | null = null;
  private restore: (() => HTMLElement | null) | null = null;
  private generation = 0;
  private readonly container: HTMLElement;

  constructor(container: HTMLElement) {
    this.container = container;
  }

  get element(): HTMLDialogElement | null {
    return this.node;
  }

  show(node: HTMLDialogElement, restore: () => HTMLElement | null, cancelled: () => void): void {
    this.close(false);
    this.restore = restore;
    this.cancelled = cancelled;
    this.node = node;
    node.addEventListener("cancel", (event) => {
      event.preventDefault();
      this.cancelled?.();
    });
    this.container.replaceChildren(node);
    node.showModal();
    node.querySelector<HTMLElement>("[tabindex='-1']")?.focus();
  }

  update(next: HTMLDialogElement): void {
    const current = this.node;
    if (!current?.open || current.id !== next.id) return;
    const active = document.activeElement;
    let focus: FocusPoint | null = null;
    if (active instanceof HTMLElement && current.contains(active)) {
      const input = active instanceof HTMLInputElement ? active : null;
      focus = {
        id: active.id,
        name: input?.name ?? null,
        value: input?.type === "checkbox" ? input.value : null,
        start: input?.selectionStart ?? null,
        end: input?.selectionEnd ?? null,
      };
    }
    const scroll = current.scrollTop;
    current.replaceChildren(...next.childNodes);
    current.scrollTop = scroll;
    if (focus) {
      const selected = focus.id
        ? current.querySelector<HTMLElement>(`#${CSS.escape(focus.id)}`)
        : focus.name
          ? [...current.querySelectorAll<HTMLInputElement>("input")].find(
              (item) =>
                item.name === focus.name && (focus.value === null || item.value === focus.value),
            )
          : null;
      selected?.focus({ preventScroll: true });
      if (selected instanceof HTMLInputElement && focus.start !== null && focus.end !== null)
        selected.setSelectionRange(focus.start, focus.end);
    }
  }

  close(restore = true): void {
    const focus = this.restore;
    const generation = ++this.generation;
    this.restore = null;
    this.cancelled = null;
    if (this.node?.open) this.node.close();
    this.node?.replaceChildren();
    this.node?.remove();
    this.node = null;
    if (restore && focus)
      queueMicrotask(() => {
        if (generation !== this.generation || this.node || document.hidden) return;
        const target = focus();
        if (target?.isConnected && !target.matches(":disabled"))
          target.focus({ preventScroll: true });
      });
  }
}
