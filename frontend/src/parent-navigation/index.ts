import { childPath, requestedChild } from "../parent-overview/selection.ts";
import "./style.css";

const tabs = [
  ["home", "/parent", "house", "首页"],
  ["training", "/parent/training", "clipboard-text", "训练"],
  ["reports", "/parent/reports", "chart-bar", "报告"],
  ["messages", "/parent/messages", "chat-text", "消息"],
  ["me", "/parent/me", "user", "我的"],
] as const;

type ParentTab = (typeof tabs)[number][0];

const familyPaths = new Set<string>([
  ...tabs.map(([, path]) => path),
  "/children",
  "/family",
  "/parent/analysis",
  "/parent/trends",
  "/expression-records",
  "/recognition-profile",
]);
const boundBack = new WeakSet<HTMLAnchorElement>();

function normalClick(event: MouseEvent): boolean {
  return (
    !event.defaultPrevented &&
    event.button === 0 &&
    !event.metaKey &&
    !event.ctrlKey &&
    !event.shiftKey &&
    !event.altKey
  );
}

function sourcePage(): URL | null {
  if (!URL.canParse(document.referrer)) return null;
  const source = new URL(document.referrer);
  if (
    source.origin !== location.origin ||
    !familyPaths.has(source.pathname) ||
    source.href === location.href
  ) {
    return null;
  }
  return source;
}

export function bindParentBack(
  link: HTMLAnchorElement,
  childId: string | null = requestedChild(location.search) ?? null,
): void {
  const source = sourcePage();
  link.href = source?.href ?? childPath("/parent", childId);
  link.setAttribute("aria-label", source ? "返回上一页" : "返回家长首页");
  if (boundBack.has(link)) return;
  boundBack.add(link);
  link.addEventListener("click", (event) => {
    if (normalClick(event) && sourcePage() && history.length > 1) {
      event.preventDefault();
      history.back();
    }
  });
}

function createTabs(): HTMLElement {
  const nav = document.createElement("nav");
  nav.className = "parent-tabs";
  nav.setAttribute("aria-label", "家长端导航");
  for (const [key, path, symbol, label] of tabs) {
    const link = document.createElement("a");
    link.href = path;
    link.dataset.parentTab = key;
    const icon = document.createElement("i");
    icon.className = `ph-duotone ph-${symbol}`;
    icon.setAttribute("aria-hidden", "true");
    const text = document.createElement("span");
    text.textContent = label;
    link.append(icon, text);
    link.addEventListener("click", (event) => {
      if (normalClick(event) && link.pathname === location.pathname) event.preventDefault();
    });
    nav.append(link);
  }
  document.body.classList.add("parent-tabs-page");
  document.body.append(nav);
  return nav;
}

export function mountParentTabs(
  active: ParentTab,
  childId: string | null = requestedChild(location.search) ?? null,
): void {
  const nav = document.querySelector<HTMLElement>(".parent-tabs") ?? createTabs();
  for (const [key, path] of tabs) {
    const link = nav.querySelector<HTMLAnchorElement>(`a[data-parent-tab="${key}"]`);
    if (!link) continue;
    link.href = childPath(path, childId);
    if (key === active) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
}
