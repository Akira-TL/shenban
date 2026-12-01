import type { FamilyPageState, ParentDestination } from "./contracts.ts";
import type { IconName } from "./dom.ts";
import { renderChildSelector } from "./children.ts";
import { renderConsentEntry } from "./consents.ts";
import { actionButton, element, emptyState, notice } from "./dom.ts";
import { renderFamilySection } from "./family.ts";
import { renderGrantList } from "./grants.ts";

const destinations: readonly {
  readonly key: ParentDestination;
  readonly label: string;
  readonly icon: IconName;
}[] = [
  { key: "home", label: "首页", icon: "house" },
  { key: "training", label: "训练", icon: "clipboard-text" },
  { key: "reports", label: "报告", icon: "chart-bar" },
  { key: "messages", label: "消息", icon: "chat-text" },
  { key: "profile", label: "我的", icon: "user" },
];

function header(state: FamilyPageState): HTMLElement {
  const header = element("header", "family-header");
  const back = actionButton(
    "",
    "back",
    state.busy || !state.navigation.back.enabled,
    "family-icon-button",
    "arrow-left",
  );
  back.setAttribute("aria-label", "返回");
  back.title = state.navigation.back.unavailableReason ?? "返回上一页";
  const title = element("h1", "", "家庭与授权");
  title.id = "family-page-title";
  title.tabIndex = -1;
  const brand = element("img", "family-brand");
  brand.src = "/assets/brand/logo.png";
  brand.alt = "声伴";
  brand.width = 88;
  brand.height = 34;
  header.append(back, title, brand);
  return header;
}

function navigation(state: FamilyPageState): HTMLElement {
  const nav = element("nav", "family-parent-nav");
  nav.setAttribute("aria-label", "家长导航");
  for (const destination of destinations) {
    const entry = state.navigation[destination.key];
    const button = actionButton(
      destination.label,
      "navigate",
      state.busy || !entry.enabled,
      `family-nav-button${destination.key === "profile" ? " family-nav-current" : ""}`,
      destination.icon,
    );
    button.dataset.destination = destination.key;
    if (destination.key === "profile") button.setAttribute("aria-current", "page");
    if (!entry.enabled) {
      button.title = entry.unavailableReason ?? "此家长页面尚未开放";
      button.setAttribute("aria-label", `${destination.label}，${button.title}`);
    }
    nav.append(button);
  }
  return nav;
}

function unavailable(state: FamilyPageState): HTMLElement {
  if (state.phase === "loading") {
    const loading = element("div", "family-loading", "正在读取家庭与授权…");
    loading.setAttribute("role", "status");
    return loading;
  }
  const signedOut =
    state.phase === "signed-out" || state.phase === "expired" || state.session === null;
  const content = emptyState(
    signedOut ? "请重新确认账号" : "暂时无法查看家庭与授权",
    signedOut
      ? "登录后重新核对监护关系，即可查看所管理孩子的授权。"
      : "请重新核对当前账号与监护关系，再读取家庭资料。",
    signedOut ? "user-circle" : "lock-key",
  );
  content.append(
    actionButton(
      signedOut ? "前往账号" : "重新读取",
      signedOut ? "account" : "page-retry",
      state.busy || (signedOut && !state.navigation.account.enabled),
      "family-button family-button-primary",
    ),
  );
  return content;
}

export function buildFamilyPage(state: FamilyPageState): HTMLElement {
  const root = element("div", "family-view family-page");
  root.dataset.page = "family";
  root.append(header(state));
  const main = element("main", "family-main");
  main.setAttribute("aria-labelledby", "family-page-title");
  main.setAttribute("aria-busy", String(state.busy || state.phase === "loading"));
  const feedback = notice(state.notice, true);
  if (feedback) main.append(feedback);
  if ((state.phase !== "ready" && state.phase !== "stale") || state.session === null) {
    main.append(unavailable(state));
  } else {
    main.append(renderChildSelector(state));
    if (state.phase === "stale") {
      const warning = element(
        "p",
        "family-inline-warning",
        "家庭资料尚未核对，请重新读取后再修改。",
      );
      warning.setAttribute("role", "status");
      main.append(
        warning,
        actionButton("重新读取家庭资料", "page-retry", state.busy, undefined, "arrows-clockwise"),
      );
    }
    const child = state.selectedChild;
    const authorized =
      child !== null &&
      child.status === "active" &&
      state.session.identity.guardianChildIds.includes(child.childId);
    if (!authorized) {
      main.append(
        emptyState(
          child ? "请核对监护关系" : "先选择当前孩子",
          child
            ? "当前账号尚不能查看这个孩子的家庭资料，请重新读取孩子列表。"
            : "家庭成员、协同授权与用途同意均按孩子分别管理。",
          "users",
        ),
      );
    } else {
      const layout = element("div", "family-layout");
      const canManage = state.canManage && state.phase === "ready";
      layout.append(
        renderFamilySection(state, canManage),
        renderGrantList(state, canManage),
        renderConsentEntry(state),
      );
      main.append(layout);
    }
    const unavailableNavigation = destinations.some(
      (destination) => !state.navigation[destination.key].enabled,
    );
    if (unavailableNavigation)
      main.append(element("p", "family-navigation-help", "灰色导航入口暂未开放，当前位于“我的”。"));
  }
  root.append(main, navigation(state));
  return root;
}
