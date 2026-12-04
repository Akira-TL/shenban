import "@fontsource-variable/noto-sans-sc";
import { showChildNavigation } from "../companion/navigation.ts";
import { errorMessage, isForbidden } from "./api.ts";
import { detail, wall } from "./badges.ts";
import { type RewardPage, startRewardPage } from "./context.ts";
import { clearLocal } from "./draft.ts";
import { shop } from "./shop.ts";
import { wardrobe } from "./wardrobe.ts";
import "./style.css";

const shell = document.querySelector<HTMLElement>("[data-reward-page]");
const content = document.querySelector<HTMLElement>("#reward-content");
const back = document.querySelector<HTMLAnchorElement>("#reward-back");
const state = document.querySelector<HTMLElement>("#reward-state");
const refresh = document.querySelector<HTMLButtonElement>("#reward-refresh");
const activate = document.querySelector<HTMLAnchorElement>("#reward-activate");

if (shell && content && back && state && refresh && activate) {
  const page = shell.dataset.rewardPage;
  if (
    page === "outfit" ||
    page === "preview" ||
    page === "shop" ||
    page === "badges" ||
    page === "badge"
  ) {
    mount(page, content, back, state, refresh, activate);
  }
}

function mount(
  page: Exclude<RewardPage, "companion">,
  root: HTMLElement,
  back: HTMLAnchorElement,
  state: HTMLElement,
  refresh: HTMLButtonElement,
  activate: HTMLAnchorElement,
): void {
  const initialBack = back.href;
  let abandon: AbortController | null = null;
  function reset(): void {
    abandon?.abort();
    abandon = null;
    root.replaceChildren();
    root.hidden = true;
    back.href = initialBack;
    state.hidden = false;
    state.textContent = "正在核对儿童模式…";
    activate.hidden = true;
    refresh.disabled = true;
    if (page === "badges") showChildNavigation(null, "成长");
  }

  function fail(error: unknown): void {
    if (isForbidden(error)) {
      clearLocal();
      reset();
      activate.hidden = false;
    }
    state.textContent = errorMessage(error);
    state.hidden = false;
    refresh.disabled = false;
  }

  const reload = startRewardPage(
    page,
    reset,
    (scope, result, retry) => {
      abandon = new AbortController();
      const signal = AbortSignal.any([scope.signal, abandon.signal]);
      const view = { root, back, scope: { ...scope, signal }, result, fail, refresh: retry };
      state.hidden = true;
      root.hidden = false;
      refresh.disabled = false;
      if (page === "outfit" || page === "preview") wardrobe(view, page === "preview");
      else if (page === "shop") shop(view);
      else if (page === "badges") {
        wall(view);
        showChildNavigation(scope.childId, "成长");
      } else detail(view);
    },
    fail,
  );
  refresh.addEventListener("click", reload);
}
