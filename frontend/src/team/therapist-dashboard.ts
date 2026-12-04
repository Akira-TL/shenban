import "../plans/therapist.ts";
import "./styles/dashboard.css";
import "./styles/therapist-dashboard.css";
import { control } from "../plans/navigation.ts";

function showDashboard(): void {
  const main = control("therapist-main", HTMLElement);
  const scope = control("therapist-scope", HTMLElement);
  const metricSection = control("therapist-overview", HTMLElement);
  const panels = main.querySelector<HTMLElement>(".therapist-dashboard-panels");
  const tools = main.querySelector<HTMLElement>(".therapist-header-tools");
  const sidebar = document.querySelector<HTMLElement>(".plan-sidebar");
  if (!panels || !tools || !sidebar || !main.parentElement) return;

  main.parentElement.classList.add("dashboard-shell", "therapist-dashboard");
  main.classList.add("dashboard-main");
  sidebar.classList.add("dashboard-sidebar");
  control("therapist-title", HTMLElement).textContent = "工作台";
  const selectors = control("therapist-selectors", HTMLElement);
  tools.prepend(selectors);
  for (const item of scope.querySelectorAll<HTMLElement>(
    ".therapist-greeting, .therapist-welcome-image",
  ))
    item.hidden = false;

  const shortcuts = Array.from(
    panels.querySelectorAll<HTMLAnchorElement>("[data-therapist-source]"),
    (link) => ({ link, source: control(link.dataset.therapistSource ?? "", HTMLAnchorElement) }),
  );
  const metricLinks = metricSection.querySelectorAll<HTMLAnchorElement>("a[role='link']");
  const values = metricSection.querySelectorAll<HTMLElement>(".dashboard-metric-value");
  const refresh = (): void => {
    panels.hidden = metricSection.hidden;
    selectors.hidden = scope.hidden;
    for (const field of values) {
      field.toggleAttribute("data-empty", !/^\d/.test(field.textContent ?? ""));
    }
    for (const link of metricLinks) {
      if (link.hasAttribute("href")) link.removeAttribute("aria-disabled");
      else link.setAttribute("aria-disabled", "true");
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
  for (const link of new Set([...metricLinks, ...shortcuts.map(({ source }) => source)]))
    observer.observe(link, { attributeFilter: ["href", "hidden"] });
  for (const field of values) observer.observe(field, { childList: true, characterData: true });
  refresh();
}

if (location.pathname === "/therapist") showDashboard();
