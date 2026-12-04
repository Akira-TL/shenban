import { rewardAsset, type RewardScope } from "./api.ts";
import { rewardPath, type RewardPage, type RewardSnapshot } from "./context.ts";
import type { Item, RewardData, Slots } from "./models.ts";

export interface PageView {
  readonly scope: RewardScope;
  readonly result: RewardSnapshot;
  readonly root: HTMLElement;
  readonly back: HTMLAnchorElement;
  readonly fail: (error: unknown) => void;
  readonly refresh: () => void;
}

export function element<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  value?: string,
  className?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (value !== undefined) node.textContent = value;
  if (className) node.className = className;
  return node;
}

export function glyph(name: string): HTMLElement {
  const node = element("i", undefined, `ph-duotone ph-${name}`);
  node.setAttribute("aria-hidden", "true");
  return node;
}

export function button(label: string, run: () => void, variant = ""): HTMLButtonElement {
  const node = element("button", label, `rewards-button ${variant}`);
  node.type = "button";
  node.addEventListener("click", run);
  return node;
}

export function link(
  label: string,
  page: RewardPage,
  scope: RewardScope,
  selections?: Record<string, string>,
  variant = "",
): HTMLAnchorElement {
  const node = element("a", label, `rewards-button ${variant}`);
  node.href = rewardPath(page, scope.childId, selections);
  return node;
}

export function describe(value: string): HTMLElement {
  return element("p", value, "rewards-state");
}

export function formatDay(value: string, timezone: string): string {
  return new Intl.DateTimeFormat("zh-CN", { timeZone: timezone, dateStyle: "medium" }).format(
    new Date(value),
  );
}

export function formatExpiry(value: string, timezone: string): string {
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: timezone,
    dateStyle: "short",
    timeStyle: "short",
  }).format(new Date(value));
}

export function progress(label: string, current: number, target: number): HTMLProgressElement {
  const node = element("progress");
  node.setAttribute("aria-label", label);
  node.max = target;
  node.value = Math.min(current, target);
  return node;
}

export function filters(
  choices: Record<string, string>,
  selected: string,
  choose: (next: string) => void,
  label: string,
): HTMLElement {
  const group = element("div", undefined, "rewards-filters");
  group.setAttribute("role", "group");
  group.setAttribute("aria-label", label);
  for (const [key, value] of Object.entries(choices)) {
    const filter = button(
      value,
      () => {
        choose(key);
        document
          .querySelector<HTMLElement>(`[aria-label="${label}"] [aria-pressed="true"]`)
          ?.focus();
      },
      "rewards-filter",
    );
    filter.value = key;
    filter.setAttribute("aria-pressed", String(selected === key));
    group.append(filter);
  }
  return group;
}

export function art(scope: RewardScope, assetId: string, alt = ""): HTMLImageElement {
  const image = element("img");
  image.src = rewardAsset(scope, assetId);
  image.alt = alt;
  image.decoding = "async";
  image.addEventListener(
    "error",
    () => {
      image.hidden = true;
      image.parentElement?.classList.add("rewards-art-missing");
    },
    { once: true },
  );
  return image;
}

export function itemArt(scope: RewardScope, item: Item): HTMLElement {
  const face = element("span", undefined, "rewards-item-art");
  const fallback = element(
    "span",
    item.assetId ? "素材暂不可用" : item.slotName,
    "rewards-art-fallback",
  );
  if (item.assetId) {
    const image = art(scope, item.assetId);
    face.append(fallback, image);
  } else {
    face.classList.add("rewards-art-missing");
    face.append(fallback);
  }
  return face;
}

export function compatible(item: Item, selected: Slots, items: readonly Item[]): boolean {
  return !Object.entries(selected).some(([slot, identifier]) => {
    if (slot === item.slot) return false;
    const equipped = items.find((candidate) => candidate.itemId === identifier);
    return item.conflictsWith.includes(slot) || equipped?.conflictsWith.includes(item.slot);
  });
}

export function stage(scope: RewardScope, data: RewardData, selected: Slots): HTMLElement {
  const wrapper = element("div", undefined, "rewards-stage");
  if (!data.companionAssetId) {
    wrapper.append(describe("伙伴预览素材暂未开放。"));
    return wrapper;
  }
  const canvas = element("div", undefined, "rewards-canvas");
  const base = art(scope, data.companionAssetId, "伙伴");
  base.className = "rewards-companion-art";
  canvas.append(base);
  let matched = 0;
  for (const [slot, id] of Object.entries(selected)) {
    const item = data.items.find((entry) => entry.itemId === id);
    if (
      !item?.assetId ||
      item.slot !== slot ||
      !data.ownedItemIds.includes(id) ||
      !compatible(item, selected, data.items)
    ) {
      continue;
    }
    const image = art(scope, item.assetId, item.name);
    image.style.zIndex = String(item.category === "scene" ? 0 : item.layer + 2);
    canvas.append(image);
    matched += 1;
  }
  const fallback = element("p", "部分预览素材暂不可用。", "rewards-art-fallback");
  if (matched < Object.keys(selected).length) canvas.classList.add("rewards-art-missing");
  canvas.append(fallback);
  wrapper.append(canvas);
  return wrapper;
}

export function dialog(root: HTMLElement, title: string, copy: string): HTMLDialogElement {
  const modal = element("dialog", undefined, "rewards-dialog");
  const heading = element("h2", title);
  heading.id = `rewards-dialog-${crypto.randomUUID()}`;
  modal.setAttribute("aria-labelledby", heading.id);
  modal.append(heading, element("p", copy));
  root.append(modal);
  modal.addEventListener("close", () => modal.remove(), { once: true });
  return modal;
}
