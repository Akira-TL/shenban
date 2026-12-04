import { errorMessage, isForbidden, RewardError, saveOutfit, snapshot } from "./api.ts";
import { rewardPath } from "./context.ts";
import {
  type CategorySelection,
  type Draft,
  isWardrobeCategory,
  removeDraft,
  wardrobeDraft,
  writeDraft,
} from "./draft.ts";
import { code, type Item, sameSlots, type Slots, outfitCategories } from "./models.ts";
import { previewZoom } from "./preview-zoom.ts";
import {
  button,
  compatible,
  describe,
  dialog,
  element,
  filters,
  itemArt,
  link,
  type PageView,
  stage,
} from "./view.ts";

function swapOutfitChoices(viewport: HTMLElement, previous: HTMLElement, next: HTMLElement): void {
  if (
    matchMedia("(prefers-reduced-motion: reduce)").matches ||
    typeof previous.getAnimations !== "function"
  ) {
    viewport.replaceChildren(next);
    return;
  }
  previous.inert = true;
  previous.setAttribute("aria-hidden", "true");
  previous.classList.remove("rewards-outfit-incoming");
  previous.classList.add("rewards-outfit-outgoing");
  next.classList.add("rewards-outfit-incoming");
  viewport.replaceChildren(next, previous);

  const animations = [...previous.getAnimations(), ...next.getAnimations()];
  void Promise.allSettled(animations.map((animation) => animation.finished)).then(() => {
    previous.remove();
    next.classList.remove("rewards-outfit-incoming");
  });
}

export function wardrobe(view: PageView, preview: boolean): void {
  const { scope, root, back } = view;
  let data = view.result.data;
  let draft = wardrobeDraft(scope, data.outfit);
  let message = preview && draft.key ? "上次保存的回执待核对，可以重试原保存。" : "";
  let busy = false;
  let leaving = false;
  let zoom = 1;

  function dirty(): boolean {
    return !sameSlots(draft.slots, draft.base.slots);
  }

  function setDraft(next: Draft): void {
    draft = next;
    writeDraft(scope, draft);
  }

  function withSelection(selection: CategorySelection): Draft["selections"] {
    return { ...draft.selections, [draft.category]: selection };
  }

  function update(next: Slots, selections = draft.selections): void {
    const key = sameSlots(next, draft.slots) ? draft.key : undefined;
    setDraft({ ...draft, slots: next, selections, key });
  }

  function equip(item: Item): void {
    if (!item.assetId || !data.ownedItemIds.includes(item.itemId)) {
      message = "这件装扮当前无法试穿。";
      return;
    }
    const selection = draft.selections[draft.category];
    const inView =
      (!draft.category || item.category === draft.category) &&
      (!selection?.slotFilter || item.slot === selection.slotFilter);
    const selections = inView
      ? withSelection({ ...selection, browseItemId: item.itemId })
      : draft.selections;
    if (!compatible(item, draft.slots, data.items)) {
      setDraft({ ...draft, selections });
      message = "这件装扮与当前搭配有冲突。你可以先移除冲突部位。";
    } else {
      update({ ...draft.slots, [item.slot]: item.itemId }, selections);
      message = `正在试穿${item.name}。`;
    }
  }

  if (preview) {
    const url = new URL(location.href);
    const selected = url.searchParams.getAll("itemId");
    if (selected.length) {
      const item =
        selected.length === 1 && code(selected[0])
          ? data.items.find((entry) => entry.itemId === selected[0])
          : undefined;
      if (item) equip(item);
      else message = "这件装扮暂不可用。";
      url.searchParams.delete("itemId");
      history.replaceState(history.state, "", url.pathname + url.search);
    }
  }

  function go(href: string): void {
    leaving = true;
    location.assign(href);
  }

  function internal(anchor: HTMLAnchorElement): HTMLAnchorElement {
    anchor.addEventListener("click", (event) => {
      if (event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      go(anchor.href);
    });
    return anchor;
  }

  const warn = (event: BeforeUnloadEvent): void => {
    if (!leaving && !scope.signal.aborted && dirty()) {
      event.preventDefault();
      event.returnValue = "";
    }
  };
  const listeners = new AbortController();
  scope.signal.addEventListener("abort", () => listeners.abort(), { once: true });
  window.addEventListener("beforeunload", warn, { signal: listeners.signal });
  back.href = rewardPath(preview ? "outfit" : "companion", scope.childId);
  back.addEventListener(
    "click",
    (event) => {
      if (event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      if (busy) return;
      if (preview || !dirty()) {
        go(back.href);
        return;
      }
      const modal = dialog(root, "保存这次搭配吗？", "你可以去预览并保存，也可以恢复之前的装扮。");
      const actions = element("div", undefined, "rewards-actions");
      actions.append(
        button("去预览", () => go(rewardPath("preview", scope.childId)), "rewards-primary"),
        button("放弃修改", () => {
          removeDraft();
          go(back.href);
        }),
        button("继续试穿", () => modal.close()),
      );
      modal.append(actions);
      modal.showModal();
    },
    { signal: listeners.signal },
  );

  function itemButton(item: Item): HTMLButtonElement {
    const selected = draft.slots[item.slot] === item.itemId;
    const itemButton = button(
      item.name,
      () => {
        equip(item);
        render();
        root.querySelector<HTMLElement>(`[data-item-id="${item.itemId}"]`)?.focus();
      },
      "rewards-item",
    );
    itemButton.dataset.itemId = item.itemId;
    itemButton.setAttribute("aria-pressed", String(selected));
    if (item.assetId && draft.selections[draft.category]?.browseItemId === item.itemId) {
      itemButton.setAttribute("aria-current", "true");
    }
    itemButton.disabled = !item.assetId || busy;
    itemButton.prepend(itemArt(scope, item));
    itemButton.append(
      element("small", item.assetId ? (selected ? "已试穿" : item.slotName) : "暂不可试穿"),
    );
    return itemButton;
  }

  function controls(artwork: HTMLElement): HTMLElement {
    const panel = element("section", undefined, "rewards-dressing");
    const viewport = element("div", undefined, "rewards-outfit-viewport");
    let current = outfitChoices();

    function chooseCategory(category: string): void {
      if (scope.signal.aborted || !isWardrobeCategory(category) || category === draft.category)
        return;
      setDraft({ ...draft, category });
      const previous = current;
      current = outfitChoices();
      for (const tab of tabs.querySelectorAll("button"))
        tab.setAttribute("aria-pressed", String(tab.value === category));
      swapOutfitChoices(viewport, previous, current);
    }

    const tabs = filters(
      { "": "全部", ...outfitCategories },
      draft.category,
      chooseCategory,
      "装扮分类",
    );
    viewport.append(current);
    panel.append(tabs, artwork, viewport);
    return panel;
  }

  function outfitChoices(): HTMLElement {
    const content = element("div", undefined, "rewards-outfit-choices");
    const owned = data.items.filter(
      (item) =>
        data.ownedItemIds.includes(item.itemId) &&
        (!draft.category || item.category === draft.category),
    );
    const foundSlots = Object.fromEntries(owned.map((item) => [item.slot, item.slotName]));
    const selection: CategorySelection = draft.selections[draft.category] ?? {};
    const storedSlot = selection.slotFilter;
    const slotFilter = storedSlot && Object.hasOwn(foundSlots, storedSlot) ? storedSlot : undefined;
    const browseItemId = owned.some(
      (item) => item.assetId && item.itemId === selection.browseItemId,
    )
      ? selection.browseItemId
      : undefined;
    if (storedSlot !== slotFilter || selection.browseItemId !== browseItemId)
      setDraft({ ...draft, selections: withSelection({ slotFilter, browseItemId }) });
    const options = owned.filter((item) => !slotFilter || item.slot === slotFilter);
    const available = options.filter((item) => item.assetId);
    const current = available.findIndex((item) => item.itemId === browseItemId);
    if (Object.keys(foundSlots).length > 1)
      content.append(
        filters(
          { "": "所有部位", ...foundSlots },
          slotFilter ?? "",
          (slot) => {
            const selected = slot || undefined;
            if (selected === slotFilter) return;
            setDraft({
              ...draft,
              selections: withSelection({ slotFilter: selected, browseItemId }),
            });
            render();
          },
          "装扮部位",
        ),
      );
    if (!options.length) {
      content.append(
        describe(
          data.policyStatus === "unavailable"
            ? "装扮规则和素材暂未开放。"
            : "这个分类还没有可查看的已拥有装扮。",
        ),
      );
    } else {
      const actions = element("div", undefined, "rewards-actions rewards-outfit-steps");
      const anchor =
        current < 0
          ? available.findIndex((item) => draft.slots[item.slot] === item.itemId)
          : current;
      for (const [delta, label] of [
        [-1, "上一件"],
        [1, "下一件"],
      ] as const) {
        const step = String(delta);
        const change = button(label, () => {
          if (!available.length) return;
          const index =
            anchor < 0 && delta < 0
              ? available.length - 1
              : (anchor + delta + available.length) % available.length;
          const item = available[index];
          if (!item) return;
          equip(item);
          render();
          root.querySelector<HTMLButtonElement>(`[data-outfit-step="${step}"]`)?.focus();
        });
        change.dataset.outfitStep = step;
        change.disabled = !available.length || busy;
        actions.append(change);
      }
      const grid = element("div", undefined, "rewards-grid rewards-tiles");
      grid.append(...options.map(itemButton));
      content.append(actions, grid);
    }
    if (data.ownedItemIds.some((id) => !data.items.some((item) => item.itemId === id))) {
      content.append(describe("部分已拥有装扮暂时无法查看。"));
    }
    return content;
  }

  function rebase(keepEdits: boolean): void {
    const next = { ...data.outfit.slots };
    if (keepEdits) {
      const changed = new Set([...Object.keys(draft.base.slots), ...Object.keys(draft.slots)]);
      for (const slot of changed) {
        const item = draft.slots[slot];
        if (item === draft.base.slots[slot]) continue;
        if (item !== undefined) next[slot] = item;
        else delete next[slot];
      }
    }
    setDraft({ ...draft, base: data.outfit, slots: next, key: undefined });
    message = keepEdits ? "已把这次改动放在最新搭配上。请再次核对预览。" : "已读取最新保存的搭配。";
    render();
  }

  function rebasing(): HTMLElement {
    const panel = element("section", undefined, "rewards-panel");
    panel.append(element("h2", "已保存的搭配有变化"));
    const latest = Object.entries(data.outfit.slots).map(([slot, id]) => {
      const item = data.items.find((entry) => entry.itemId === id);
      return item ? `${item.slotName} · ${item.name}` : `${slot} · 暂不可用`;
    });
    panel.append(describe(latest.length ? latest.join("、") : "最新搭配没有装备。"));
    const actions = element("div", undefined, "rewards-actions");
    actions.append(
      button("在最新搭配上保留修改", () => rebase(true)),
      button("使用最新搭配", () => rebase(false)),
    );
    panel.append(actions);
    return panel;
  }

  async function submit(): Promise<void> {
    if (busy || scope.signal.aborted) return;
    busy = true;
    const retry = !!draft.key;
    const key = draft.key ?? crypto.randomUUID();
    setDraft({ ...draft, key });
    message = "正在保存搭配…";
    render();
    try {
      const saved = await saveOutfit(
        scope,
        { slots: draft.slots, expectedRevision: draft.base.revision },
        key,
      );
      if (retry) {
        data = (await snapshot(scope)).data;
        if (data.outfit.revision > saved.revision) {
          setDraft({ ...draft, key: undefined });
          message = "原保存已确认，当前搭配后来有更新。可以查看或保留这次的改动。";
          return;
        }
        if (data.outfit.revision !== saved.revision || !sameSlots(data.outfit.slots, saved.slots)) {
          throw new RewardError("当前搭配和保存回执暂无法核对。", 0);
        }
      }
      removeDraft();
      go(rewardPath("companion", scope.childId));
    } catch (error: unknown) {
      if (scope.signal.aborted) return;
      if (isForbidden(error)) {
        view.fail(error);
        return;
      }
      if (error instanceof RewardError && [404, 409, 422].includes(error.status)) {
        setDraft({ ...draft, key: undefined });
      }
      message =
        error instanceof RewardError && error.status === 409
          ? error.message
          : `${errorMessage(error)} 搭配草稿仍在。`;
      if (error instanceof RewardError && error.status === 409) {
        try {
          data = (await snapshot(scope)).data;
        } catch (refreshError: unknown) {
          if (!scope.signal.aborted && isForbidden(refreshError)) {
            view.fail(refreshError);
            return;
          }
        }
      }
    } finally {
      busy = false;
      if (!scope.signal.aborted && !leaving) render();
    }
  }

  function render(): void {
    if (scope.signal.aborted) return;
    root.replaceChildren();
    const state = element("p", message, "rewards-live");
    state.setAttribute("role", "status");
    state.hidden = !message;
    const artwork = stage(scope, data, draft.slots);
    root.append(preview ? artwork : controls(artwork), state);
    if (data.hasUnavailableEquipment && !dirty()) {
      root.append(describe("有些已保存的装扮已无法显示，可以移除后重新保存。"));
    }
    if (!preview) {
      const actions = element("div", undefined, "rewards-actions");
      actions.append(internal(link("去服饰商店", "shop", scope)));
      if (dirty())
        actions.append(
          button("取消试穿", () => {
            setDraft({ ...draft, base: data.outfit, slots: data.outfit.slots, key: undefined });
            message = "已恢复保存的搭配。";
            render();
          }),
        );
      const previewLink = link(
        "预览装扮",
        "preview",
        scope,
        undefined,
        "rewards-primary rewards-footer",
      );
      root.append(actions, internal(previewLink));
      return;
    }
    if (data.companionAssetId) {
      root.append(
        previewZoom(artwork, zoom, (value) => {
          zoom = value;
        }),
      );
    }
    const equipped = Object.entries(draft.slots);
    const panel = element("section", undefined, "rewards-equipped");
    const heading = element("h2", `已搭配 ${equipped.length} 件`);
    heading.tabIndex = -1;
    const grid = element("div", undefined, "rewards-grid rewards-tiles");
    panel.append(heading);
    for (const [slot, id] of equipped) {
      const item = data.items.find((entry) => entry.itemId === id);
      const row = element("div", undefined, "rewards-card");
      if (item)
        row.append(
          itemArt(scope, item),
          element("span", item.name),
          element("small", item.slotName),
        );
      else row.append(element("span", "暂不可用的装扮"));
      const remove = button("移除", () => {
        const next = { ...draft.slots };
        delete next[slot];
        update(next);
        message = "已从预览移除。";
        render();
        root.querySelector<HTMLElement>(".rewards-equipped h2")?.focus();
      });
      remove.setAttribute("aria-label", `移除${item?.name ?? slot}`);
      remove.disabled = busy;
      row.append(remove);
      grid.append(row);
    }
    panel.append(equipped.length ? grid : describe("还没有选择装扮。"));
    root.append(panel);
    const conflict = data.outfit.revision !== draft.base.revision;
    if (conflict) root.append(rebasing());
    const save = button(
      draft.key ? "重试原保存" : "保存装扮",
      () => void submit(),
      "rewards-primary rewards-footer",
    );
    save.disabled =
      busy || (!draft.key && (conflict || !dirty() || data.policyStatus === "unavailable"));
    const discard = button("放弃预览", () => {
      removeDraft();
      go(rewardPath("outfit", scope.childId));
    });
    discard.disabled = busy;
    root.append(discard, save);
  }

  render();
}
