import { renderSampleOverview } from "../ops-models/overview.ts";
import { navigation, pathFor, type Page } from "../ops-models/navigation.ts";
import { element, labelled, live, row, workspaceShell } from "../ops-models/workspace.ts";

const membersPath = "/ops?view=members";

function sampleList(root: HTMLElement, source: HTMLTemplateElement, params: URLSearchParams): void {
  const list = element("div", "", "ops-grid");
  const fragment = document.importNode(source.content, true);
  const items = Array.from(fragment.querySelectorAll<HTMLElement>("article[data-ops-group]"));
  const groups = new Set<string>();
  for (const item of items) {
    item.classList.add("plan-card", "ops-card");
    if (item.dataset.opsGroup) groups.add(item.dataset.opsGroup);
  }

  const group = element("select");
  group.append(new Option("全部", ""), ...Array.from(groups, (name) => new Option(name, name)));
  const search = element("input");
  search.type = "search";
  search.maxLength = 80;
  const filters = row(labelled(source.dataset.filterLabel ?? "状态", group));
  if (source.dataset.searchLabel) {
    search.value = (params.get("requestId") ?? "").slice(0, search.maxLength);
    filters.append(labelled(source.dataset.searchLabel, search));
  }
  const count = live();
  filters.append(count);

  function render(): void {
    const query = search.value.trim().toLowerCase();
    const matches = items.filter(
      (item) =>
        (!group.value || item.dataset.opsGroup === group.value) &&
        (!query || item.dataset.requestId?.toLowerCase().includes(query)),
    );
    list.replaceChildren(...matches);
    count.textContent = matches.length ? `共 ${matches.length} 条` : "没有符合条件的记录。";
  }

  group.addEventListener("change", render);
  search.addEventListener("input", render);
  render();
  root.append(filters, list);
}

export function showSamples(entryPage: Page): void {
  const params = new URLSearchParams(location.search);
  const page: Page =
    entryPage === "overview" && params.get("view") === "members" ? "members" : entryPage;
  const source = document.getElementById(
    page === "members" ? "ops-demo-members" : "ops-demo-samples",
  );
  const target = element("div");
  target.id = "ops";
  document.body.replaceChildren(target);
  document.title = `${navigation[page].label} · 声伴`;
  const { root, setLinks } = workspaceShell(target, page);
  setLinks((key) => (key === "members" ? membersPath : pathFor(key)));

  if (page === "overview") renderSampleOverview(root);
  else if (source instanceof HTMLTemplateElement) sampleList(root, source, params);
}
