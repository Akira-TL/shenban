import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/duotone/style.css";
import "@phosphor-icons/web/bold/style.css";
import "./style.css";
import { AccountError } from "../account/api.ts";
import type { SessionMetadata } from "../account/contracts.ts";
import { WorkspaceError } from "../child-workspace/session.ts";
import { DeliveryError } from "./api.ts";

export function control<T extends HTMLElement>(id: string, kind: new () => T): T {
  const element = document.getElementById(id);
  if (!(element instanceof kind)) throw new Error(`页面缺少控件 ${id}`);
  return element;
}

export function icon(name: string): HTMLElement {
  const element = document.createElement("i");
  element.className = `ph-duotone ph-${name}`;
  element.setAttribute("aria-hidden", "true");
  return element;
}

export function isAccessError(error: unknown): boolean {
  return (
    (error instanceof AccountError ||
      error instanceof WorkspaceError ||
      error instanceof DeliveryError) &&
    [401, 403, 404, 410].includes(error.status)
  );
}

export function bindReturn(link: HTMLAnchorElement, allowedPaths: readonly string[]): void {
  if (!document.referrer) return;
  const source = new URL(document.referrer);
  if (source.origin !== location.origin || !allowedPaths.includes(source.pathname)) return;
  link.href = source.href;
}

export function reloadablePage(
  reset: () => void,
  load: (signal: AbortSignal) => Promise<void>,
): () => void {
  let controller: AbortController | null = null;

  function clear(): void {
    controller?.abort();
    controller = null;
    reset();
  }

  function reload(): void {
    clear();
    if (document.hidden) return;
    controller = new AbortController();
    void load(controller.signal);
  }

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) clear();
    else reload();
  });
  window.addEventListener("pagehide", clear);
  window.addEventListener("pageshow", (event) => {
    if (event.persisted && !controller) reload();
  });
  return reload;
}

export function sessionLifetime(
  meta: SessionMetadata,
  pageSignal: AbortSignal,
  expire: () => void,
): AbortSignal {
  const remaining = Date.parse(meta.sessionExpiresAt) - Date.parse(meta.serverTime);
  const expiration = AbortSignal.timeout(Math.max(0, Math.min(remaining, 2_147_483_647)));
  expiration.addEventListener(
    "abort",
    () => {
      if (!pageSignal.aborted) expire();
    },
    { once: true, signal: pageSignal },
  );
  return AbortSignal.any([pageSignal, expiration]);
}
