import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/regular/style.css";
import "./styles.css";

export function element<K extends keyof HTMLElementTagNameMap>(
  id: string,
  tag: K,
): HTMLElementTagNameMap[K] {
  const found = document.getElementById(id);
  if (!found || found.tagName.toLowerCase() !== tag) throw new Error(`找不到页面控件 ${id}`);
  return found as HTMLElementTagNameMap[K];
}

export function create<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  content?: string,
  className?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (content) node.textContent = content;
  if (className) node.className = className;
  return node;
}

export function signalText(dbm: number | null): string {
  return dbm === null ? "信号未读取" : `信号 ${dbm} dBm`;
}

export function managementLink(childId: string, bindingId: string): string {
  return `/device-management?${new URLSearchParams({ childId, bindingId })}`;
}

export function searchLink(childId: string): string {
  return `/device-search?${new URLSearchParams({ childId })}`;
}

export function resetTimer(timer: number | undefined): undefined {
  if (timer !== undefined) window.clearTimeout(timer);
  return undefined;
}
