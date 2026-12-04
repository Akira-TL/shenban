import { type Membership, roleNames } from "../../account/contracts.ts";
import { element } from "../../grants/view/dom.ts";
import type { Period } from "../../parent-overview/contracts.ts";
import { number, periodText, valueText } from "../../parent-trends/format.ts";
import { control } from "../../plans/navigation.ts";
import { canOpenInbox } from "../notifications/api.ts";
import { OverviewChart } from "./chart.ts";
import type { Groups, OrganizationMetrics } from "./contracts.ts";

function count(amount: number | null): string {
  return amount === null ? "暂无数据" : number.format(amount);
}

function metric(field: HTMLElement, value: string, empty: boolean): void {
  field.textContent = value;
  field.toggleAttribute("data-empty", empty);
}

export class OverviewView {
  readonly organizations = control("overview-org", HTMLSelectElement);
  readonly groupChoices = control("overview-groups", HTMLElement);
  readonly chooseDates = control("overview-date-open", HTMLButtonElement);
  readonly retry = control("overview-retry", HTMLButtonElement);

  private readonly account = control("overview-account", HTMLElement);
  private readonly inbox = control("overview-inbox", HTMLAnchorElement);
  private readonly context = control("overview-context", HTMLElement);
  private readonly filters = control("overview-filters", HTMLElement);
  private readonly orgField = control("overview-org-field", HTMLElement);
  private readonly groupField = control("overview-group-field", HTMLElement);
  private readonly noGroups = control("overview-no-groups", HTMLElement);
  private readonly dateField = control("overview-date-field", HTMLElement);
  private readonly period = control("overview-period", HTMLElement);
  private readonly message = control("overview-status", HTMLElement);
  private readonly trainees = control("overview-trainees", HTMLElement);
  private readonly authorized = control("overview-authorized", HTMLElement);
  private readonly completion = control("overview-completion", HTMLElement);
  private readonly completionCount = control("overview-stat-count", HTMLElement);
  private readonly activePlans = control("overview-active-plans", HTMLElement);
  private readonly openItems = control("overview-open-items", HTMLElement);
  private readonly chart = new OverviewChart(control("overview-chart", HTMLElement));
  private readonly childrenLinks =
    document.querySelectorAll<HTMLAnchorElement>("[data-children-link]");
  private readonly trendsLinks = document.querySelectorAll<HTMLAnchorElement>("[data-trends-link]");
  private readonly batchesLinks =
    document.querySelectorAll<HTMLAnchorElement>("[data-batches-link]");
  private readonly collaborationLinks = document.querySelectorAll<HTMLAnchorElement>(
    "[data-collaboration-tasks-link]",
  );
  private readonly overviewLink = document.querySelector<HTMLAnchorElement>("[data-overview-link]");
  private canReadTasks = false;

  status(message: string, retry = false): void {
    this.message.textContent = message;
    this.retry.hidden = !retry;
  }

  showOrganizations(members: readonly Membership[], orgId: string | null, account: string): void {
    this.account.textContent = account;
    const choices = members.map((member) => new Option(`机构 ${member.orgId}`, member.orgId));
    const placeholder = new Option("请选择机构", "");
    placeholder.disabled = true;
    this.organizations.replaceChildren(placeholder, ...choices);
    this.organizations.value = orgId ?? "";
    this.orgField.hidden = members.length === 0 || (members.length === 1 && orgId !== null);
    this.filters.hidden = members.length === 0;
  }

  showGroups(directory: Groups, member: Membership, groupId: string | null | undefined): void {
    this.context.textContent = `${directory.name} · ${roleNames[member.role]}`;
    this.context.hidden = false;
    const option = this.organizations.selectedOptions[0];
    if (option) option.textContent = directory.name;
    const choices = [
      [null, "全部班组"] as const,
      ...directory.groups.map(({ groupId, name }) => [groupId, name] as const),
    ];
    this.groupChoices.replaceChildren(
      ...choices.map(([value, name]) => {
        const label = element("label", "collaboration-group");
        const input = element("input");
        input.type = "radio";
        input.name = "overview-group";
        input.value = value ?? "";
        input.checked = groupId === value;
        label.append(input, element("span", "", name));
        return label;
      }),
    );
    this.groupField.hidden = false;
    this.noGroups.hidden = directory.groups.length > 0;
    this.dateField.hidden = false;
    this.canReadTasks = member.actions.includes("collaboration.read");
    if (canOpenInbox(member)) {
      this.inbox.href = `/collaboration/notifications?${new URLSearchParams({
        orgId: directory.orgId,
      })}`;
      this.inbox.hidden = false;
    }
  }

  showPeriod(period: Period | null): void {
    this.period.textContent = period
      ? `${periodText(period)} · ${period.timezone}`
      : "请选择有效的起止日期";
  }

  setLinks(query: URLSearchParams | null): void {
    const suffix = query ? `?${query}` : "";
    if (this.overviewLink) this.overviewLink.href = `/collaboration${suffix}`;
    for (const [links, route] of [
      [this.childrenLinks, "/collaboration/children"],
      [this.trendsLinks, "/collaboration/trends"],
      [this.batchesLinks, "/collaboration/batches"],
      [this.collaborationLinks, "/collaboration/tasks"],
    ] as const) {
      for (const link of links) {
        if (query && (links !== this.collaborationLinks || this.canReadTasks)) {
          link.href = route + suffix;
          link.removeAttribute("aria-disabled");
        } else {
          link.removeAttribute("href");
          link.setAttribute("aria-disabled", "true");
        }
      }
    }
  }

  clearScope(): void {
    this.context.hidden = true;
    this.context.textContent = "";
    this.groupField.hidden = true;
    this.groupChoices.replaceChildren();
    this.dateField.hidden = true;
    this.period.textContent = "";
    this.inbox.hidden = true;
    this.inbox.removeAttribute("href");
    this.canReadTasks = false;
    this.setLinks(null);
  }

  clearResults(): void {
    this.chart.clear();
    for (const field of [this.trainees, this.completion, this.activePlans, this.openItems])
      metric(field, "暂无数据", true);
    this.authorized.textContent = "";
    this.completionCount.textContent = "";
  }

  showResults(data: OrganizationMetrics): void {
    metric(this.trainees, count(data.inTrainingChildCount), data.inTrainingChildCount === null);
    this.authorized.textContent = `训练进度授权儿童 ${count(data.authorizedChildCount)} 人`;
    const completion = data.metrics.find((metric) => metric.key === "trainingCompletionRate");
    if (completion) {
      metric(this.completion, valueText(completion), completion.value === null);
      const { numerator, denominator } = completion;
      if (denominator === null) this.completionCount.textContent = "分母暂无数据";
      else if (numerator === null)
        this.completionCount.textContent = `分母 ${count(denominator)} 项`;
      else
        this.completionCount.textContent = `已完成 ${count(numerator)}／${count(denominator)} 项`;
    }
    metric(this.activePlans, count(data.activePlanCount), data.activePlanCount === null);
    metric(
      this.openItems,
      count(data.openCollaborationCount),
      data.openCollaborationCount === null,
    );
    this.chart.show(data);
  }
}
