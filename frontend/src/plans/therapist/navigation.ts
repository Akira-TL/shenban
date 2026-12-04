import { workspacePath } from "../navigation.ts";

export const dashboardRoute = "/therapist";
export const directoryRoute = "/therapist/children";

export function workspaceRoute(): typeof dashboardRoute | typeof directoryRoute {
  return location.pathname === directoryRoute ? directoryRoute : dashboardRoute;
}

export function replaceWorkspaceScope(childId: string | null, orgId: string): void {
  const url = workspacePath(workspaceRoute(), childId, orgId) + location.hash;
  if (url !== location.pathname + location.search + location.hash) {
    history.replaceState(history.state, "", url);
  }
}

export function mountWorkspaceNavigation(main: HTMLElement, restore: () => void): void {
  document.addEventListener("click", (event) => {
    if (
      event.defaultPrevented ||
      event.button !== 0 ||
      event.metaKey ||
      event.ctrlKey ||
      event.shiftKey ||
      event.altKey ||
      !(event.target instanceof Element)
    )
      return;
    const link = event.target.closest<HTMLAnchorElement>("a[href]");
    if (
      !link ||
      link.origin !== location.origin ||
      link.hash ||
      link.hasAttribute("download") ||
      (link.target && link.target.toLowerCase() !== "_self") ||
      (link.pathname !== dashboardRoute && link.pathname !== directoryRoute)
    )
      return;
    event.preventDefault();
    if (link.href === location.href) return;
    history.pushState(null, "", link.href);
    restore();
    main.focus({ preventScroll: true });
    window.scrollTo(0, 0);
  });
  window.addEventListener("popstate", restore);
}
