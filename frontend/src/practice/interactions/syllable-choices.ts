import type { PracticeContent, PracticeItem } from "../api/catalog.ts";

interface ChoicesView {
  readonly content: PracticeContent;
  readonly track: HTMLDivElement;
  readonly buttons: readonly HTMLButtonElement[];
  index: number;
}

export function mountSyllableChoices(root: HTMLDivElement) {
  let view: ChoicesView | undefined;

  function reveal(): void {
    if (!view) return;
    const selected = view.buttons[view.index];
    const width = root.clientWidth;
    if (!selected || !width) return;
    const left = selected.offsetLeft;
    const right = left + selected.offsetWidth;
    if (left < root.scrollLeft || right > root.scrollLeft + width) {
      root.scrollLeft = (left + right - width) / 2;
    }
  }

  function show(
    content: PracticeContent,
    index: number,
    choose: (item: PracticeItem) => void,
  ): void {
    if (view?.content !== content) {
      const track = document.createElement("div");
      track.className = "practice-syllable-track";
      track.style.setProperty("--practice-syllable-count", String(content.items.length));
      const buttons = content.items.map((item) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "delivery-button";
        button.textContent = item.text;
        button.setAttribute("aria-pressed", "false");
        button.addEventListener("click", () => choose(item));
        return button;
      });
      track.append(...buttons);
      root.classList.add("practice-syllable-choices");
      root.replaceChildren(track);
      view = { content, track, buttons, index: -1 };
    }
    if (view.index === index) return;
    view.buttons[view.index]?.setAttribute("aria-pressed", "false");
    view.buttons[index]?.setAttribute("aria-pressed", "true");
    view.index = index;
    view.track.style.setProperty("--practice-syllable-index", String(index));
    reveal();
  }

  function clear(): void {
    view = undefined;
    root.classList.remove("practice-syllable-choices");
    root.replaceChildren();
  }

  if (typeof ResizeObserver !== "undefined") new ResizeObserver(reveal).observe(root);
  return { show, clear };
}
