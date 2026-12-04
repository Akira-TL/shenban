import { mountTherapistWorkspace } from "../plans/therapist.ts";
import "./styles/dashboard.css";
import "./styles/therapist-dashboard.css";
import { control } from "../plans/navigation.ts";

function mountDashboard(): (dashboard: boolean) => void {
  const main = control("therapist-main", HTMLElement);
  const scope = control("therapist-scope", HTMLElement);
  const metricSection = control("therapist-overview", HTMLElement);
  const title = control("therapist-title", HTMLElement);
  const panels = main.querySelector<HTMLElement>(".therapist-dashboard-panels");
  const tools = main.querySelector<HTMLElement>(".therapist-header-tools");
  const sidebar = document.querySelector<HTMLElement>(".plan-sidebar");
  const shell = main.parentElement;
  if (!panels || !tools || !sidebar || !shell) return () => {};
  const selectors = control("therapist-selectors", HTMLElement);
  const selectorAnchor = selectors.nextSibling;
  const decorations = scope.querySelectorAll<HTMLElement>(
    ".therapist-greeting, .therapist-welcome-image",
  );

  const shortcuts = Array.from(
    panels.querySelectorAll<HTMLAnchorElement>(
      '[data-therapist-source]:not([data-therapist-source="therapist-plans"])',
    ),
    (link) => ({ link, source: control(link.dataset.therapistSource ?? "", HTMLAnchorElement) }),
  );
  const values = metricSection.querySelectorAll<HTMLElement>(".dashboard-metric-value");
  const refresh = (): void => {
    panels.hidden = metricSection.hidden;
    selectors.hidden = scope.hidden;
    for (const field of values) {
      field.toggleAttribute("data-empty", !/^\d/.test(field.textContent ?? ""));
    }
    for (const { link, source } of shortcuts) {
      const href = source.getAttribute("href");
      if (!source.hidden && href) {
        link.href = href;
        link.removeAttribute("aria-disabled");
      } else {
        link.removeAttribute("href");
        link.setAttribute("aria-disabled", "true");
      }
    }
  };
  const observer = new MutationObserver(refresh);
  for (const section of [metricSection, scope])
    observer.observe(section, { attributeFilter: ["hidden"] });
  for (const { source } of shortcuts) observer.observe(source, { attributeFilter: ["href"] });
  for (const field of values) observer.observe(field, { childList: true, characterData: true });
  return (dashboard) => {
    shell.classList.toggle("dashboard-shell", dashboard);
    shell.classList.toggle("therapist-dashboard", dashboard);
    main.classList.toggle("dashboard-main", dashboard);
    sidebar.classList.toggle("dashboard-sidebar", dashboard);
    title.textContent = dashboard ? "工作台" : "儿童档案管理";
    document.title = `${dashboard ? "康复师工作台" : "儿童档案管理"} · 声伴`;
    if (dashboard && selectors.parentElement !== tools) tools.prepend(selectors);
    if (!dashboard && selectors.parentElement !== scope) {
      scope.insertBefore(selectors, selectorAnchor);
    }
    for (const item of decorations) item.hidden = !dashboard;
    refresh();
  };
}

mountTherapistWorkspace(mountDashboard());
