import { roleNames, type Membership } from "../../account/contracts.ts";
import { element } from "../../grants/view/dom.ts";
import type { Metric, Period } from "../../parent-overview/contracts.ts";
import { metricLabels } from "../../parent-trends/contracts.ts";
import { number, periodText, scoreText, valueText } from "../../parent-trends/format.ts";
import { control } from "../../plans/navigation.ts";
import {
  capabilityCountsText,
  capabilityLabels,
  capabilitySourceText,
  type CapabilitySeries,
} from "../overview/capabilities.ts";
import { OverviewChart } from "../overview/chart.ts";
import {
  trainingMetricKeys,
  type Groups,
  type OrganizationMetrics,
} from "../overview/contracts.ts";
import {
  changeText,
  compareCapabilities,
  completionText,
  metricDetails,
  taskCount,
} from "./comparison.ts";
import { scopeQuery, trendsPath, type Mode } from "./scope.ts";

function metricCell(metric: Metric): HTMLTableCellElement {
  const cell = element("td");
  cell.append(
    element(
      "strong",
      "",
      metric.key === "trainingCompletionRate" ? completionText(metric) : valueText(metric),
    ),
    element("p", "plan-caption", metricDetails(metric)),
  );
  return cell;
}

function capabilityCell(series: CapabilitySeries | null): HTMLTableCellElement {
  if (!series) return element("td", "plan-caption", "暂无数据");
  const cell = element("td");
  cell.append(
    element("strong", "", scoreText(series.summary.value)),
    element("p", "plan-caption", capabilityCountsText(series.summary)),
  );
  return cell;
}

export class TrendsView {
  readonly organizations = control("org-trends-org", HTMLSelectElement);
  readonly groups = control("org-trends-group", HTMLSelectElement);
  readonly dates = control("org-trends-dates", HTMLButtonElement);
  readonly modes = document.querySelectorAll<HTMLButtonElement>("[data-trend-mode]");
  readonly retry = control("org-trends-retry", HTMLButtonElement);
  readonly exportButton = control("org-trends-export-open", HTMLButtonElement);

  private readonly account = control("org-trends-account", HTMLElement);
  private readonly context = control("org-trends-context", HTMLElement);
  private readonly filters = control("org-trends-filters", HTMLElement);
  private readonly organizationField = control("org-trends-org-field", HTMLElement);
  private readonly groupField = control("org-trends-group-field", HTMLElement);
  private readonly dateField = control("org-trends-date-field", HTMLElement);
  private readonly modeField = control("org-trends-modes", HTMLElement);
  private readonly noGroups = control("org-trends-no-groups", HTMLElement);
  private readonly period = control("org-trends-period", HTMLElement);
  private readonly message = control("org-trends-status", HTMLElement);
  private readonly overviewLinks =
    document.querySelectorAll<HTMLAnchorElement>("[data-overview-path]");
  private readonly childrenLink = control("org-trends-children", HTMLAnchorElement);
  private readonly currentLink = control("org-trends-current", HTMLAnchorElement);
  private readonly results = control("org-trends-results", HTMLElement);
  private readonly chart = new OverviewChart(control("org-trends-chart", HTMLElement));
  private readonly chartPeriods = control("org-trends-chart-periods", HTMLElement);
  private readonly currentChart = control("org-trends-chart-current", HTMLButtonElement);
  private readonly previousChart = control("org-trends-chart-previous", HTMLButtonElement);
  private readonly childCount = control("org-trends-children-count", HTMLElement);
  private readonly totals = control("org-trends-totals", HTMLElement);
  private readonly comparison = control("org-trends-comparison", HTMLElement);
  private readonly currentPeriod = control("org-trends-current-period", HTMLElement);
  private readonly previousPeriod = control("org-trends-previous-period", HTMLElement);
  private readonly rows = control("org-trends-comparison-rows", HTMLElement);
  private readonly capabilityRows = control("org-trends-capability-rows", HTMLElement);

  status(message: string, retry = false): void {
    this.message.textContent = message;
    this.retry.hidden = !retry;
  }

  showOrganizations(members: readonly Membership[], orgId: string | null, account: string): void {
    this.account.textContent = account;
    const placeholder = new Option("请选择机构", "");
    placeholder.disabled = true;
    const options = members.map(({ orgId: id }) => new Option(`机构 ${id}`, id));
    this.organizations.replaceChildren(placeholder, ...options);
    this.organizations.value = orgId ?? "";
    this.filters.hidden = members.length === 0;
    this.organizationField.hidden =
      members.length === 0 || (members.length === 1 && orgId !== null);
  }

  showGroups(directory: Groups, member: Membership, groupId: string | null | undefined): void {
    this.context.textContent = `${directory.name} · ${roleNames[member.role]}`;
    this.context.hidden = false;
    const option = this.organizations.selectedOptions[0];
    if (option) option.textContent = directory.name;
    const placeholder = new Option("请选择班组", "invalid");
    placeholder.disabled = true;
    const choices = directory.groups.map((group) => new Option(group.name, group.groupId));
    this.groups.replaceChildren(placeholder, new Option("全部班组", ""), ...choices);
    this.groups.value = groupId === undefined ? "invalid" : (groupId ?? "");
    this.groupField.hidden = false;
    this.dateField.hidden = false;
    this.modeField.hidden = false;
    this.noGroups.hidden = directory.groups.length > 0;
  }

  showPeriod(period: Period | null, mode: Mode | null): void {
    this.period.textContent = period
      ? `${periodText(period)} · ${period.timezone}`
      : "请选择有效的起止日期";
    for (const choice of this.modes) {
      choice.setAttribute("aria-pressed", String(choice.dataset.trendMode === mode));
    }
  }

  setLinks(
    orgId: string | null,
    groupId: string | null,
    period: Period | null,
    mode: Mode | null,
  ): string {
    const query = orgId && period ? scopeQuery(orgId, groupId, period) : null;
    const suffix = query ? `?${query}` : "";
    for (const link of this.overviewLinks) link.href = `/collaboration${suffix}`;
    if (query) {
      this.childrenLink.href = `/collaboration/children${suffix}`;
      this.childrenLink.removeAttribute("aria-disabled");
    } else {
      this.childrenLink.removeAttribute("href");
      this.childrenLink.setAttribute("aria-disabled", "true");
    }
    if (query && mode) query.set("view", mode);
    const path = query ? `${trendsPath}?${query}` : trendsPath;
    this.currentLink.href = path;
    return path;
  }

  clearScope(): void {
    this.context.textContent = "";
    this.context.hidden = true;
    this.groupField.hidden = true;
    this.groups.replaceChildren();
    this.modeField.hidden = true;
    this.dateField.hidden = true;
    this.setLinks(null, null, null, null);
  }

  clearResults(): void {
    this.results.hidden = true;
    this.exportButton.disabled = true;
    this.chart.clear();
    this.chartPeriods.hidden = true;
    this.currentChart.onclick = null;
    this.previousChart.onclick = null;
    this.childCount.textContent = "";
    this.totals.replaceChildren();
    this.rows.replaceChildren();
    this.capabilityRows.replaceChildren();
    this.currentPeriod.textContent = "本期";
    this.previousPeriod.textContent = "上期";
    this.comparison.hidden = true;
  }

  show(current: OrganizationMetrics, previous: OrganizationMetrics | null, today: string): void {
    const completion = current.metrics.find((metric) => metric.key === "trainingCompletionRate");
    if (completion) {
      const labels = [
        ["计划任务", taskCount(completion.denominator)],
        ["完成任务", taskCount(completion.numerator)],
        ["完成率", completionText(completion)],
      ] as const;
      this.totals.replaceChildren(
        ...labels.map(([label, value]) => {
          const field = element("div");
          field.append(element("dt", "", label), element("dd", "", value));
          return field;
        }),
      );
    }
    this.childCount.textContent = `训练进度授权儿童 ${number.format(current.authorizedChildCount)} 人`;
    this.results.hidden = false;
    this.exportButton.disabled = false;
    const chart = (data: OrganizationMetrics): void => {
      this.currentChart.setAttribute("aria-pressed", String(data === current));
      this.previousChart.setAttribute("aria-pressed", String(data === previous));
      this.chart.show(data, (data === current ? previous : current)?.capabilitySeries);
    };
    if (previous) {
      this.chartPeriods.hidden = false;
      this.currentChart.onclick = () => chart(current);
      this.previousChart.onclick = () => chart(previous);
      this.showComparison(current, previous, today);
    }
    chart(current);
  }

  private showComparison(
    current: OrganizationMetrics,
    previous: OrganizationMetrics,
    today: string,
  ): void {
    this.currentPeriod.textContent = `本期 ${periodText(current.period)}`;
    this.previousPeriod.textContent = `上期 ${periodText(previous.period)}`;
    for (const key of trainingMetricKeys) {
      const first = current.metrics.find((metric) => metric.key === key);
      const second = previous.metrics.find((metric) => metric.key === key);
      if (!first || !second) continue;
      const row = element("tr");
      const label = element("th", "", metricLabels[key]);
      label.scope = "row";
      row.append(
        label,
        metricCell(first),
        metricCell(second),
        element("td", "", changeText(first, second, today)),
      );
      this.rows.append(row);
    }
    const capabilities = compareCapabilities(
      current.capabilitySeries ?? [],
      previous.capabilitySeries ?? [],
      current.period.end <= today,
    );
    const divider = element("tr", "org-trends-comparison-divider");
    const heading = element("th", "", "能力分项");
    heading.scope = "rowgroup";
    heading.colSpan = 4;
    divider.append(heading);
    this.capabilityRows.replaceChildren(divider);
    for (const { series, current, previous, change } of capabilities) {
      const row = element("tr");
      const label = element("th", "", capabilityLabels[series.metric]);
      label.scope = "row";
      label.append(element("p", "plan-caption", capabilitySourceText(series)));
      row.append(
        label,
        capabilityCell(current),
        capabilityCell(previous),
        element("td", "", change),
      );
      this.capabilityRows.append(row);
    }
    if (capabilities.length === 0) {
      const row = element("tr");
      const empty = element("td", "plan-caption", "两个周期均暂无可用的签发报告能力数据。");
      empty.colSpan = 4;
      row.append(empty);
      this.capabilityRows.append(row);
    }
    this.comparison.hidden = false;
  }
}
