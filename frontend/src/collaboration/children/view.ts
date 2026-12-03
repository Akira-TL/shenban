import { metricText } from "../../parent-overview/format.ts";
import type { ChildSummary, PlanStatus } from "../../plans/contracts.ts";
import { control } from "../../plans/navigation.ts";
import { reportPath } from "../../therapist-reports/routes.ts";
import type {
  PlanSummary,
  Reading,
  readOrganization,
  readProfile,
  readProgress,
  readSignedReports,
} from "./api.ts";
import {
  archivePath,
  batchesPath,
  childrenPath,
  overviewPath,
  tasksPath,
  type ChildrenAddress,
} from "./routes.ts";

type Profile = Awaited<ReturnType<typeof readProfile>>;
type Progress = Awaited<ReturnType<typeof readProgress>>;
type Reports = Awaited<ReturnType<typeof readSignedReports>>;
type Organization = Awaited<ReturnType<typeof readOrganization>>;

interface ChildRow {
  readonly button: HTMLButtonElement;
  readonly plan: HTMLElement;
  readonly model: HTMLElement;
}

const planStates: Readonly<Record<PlanStatus, string>> = {
  draft: "草稿",
  published: "已发布",
  active: "生效中",
  superseded: "已被替代",
  withdrawing: "撤回中",
  withdrawn: "已撤回",
};

const readingLabels = { loading: "正在读取…", denied: "未获授权", error: "暂时无法读取" };

function element<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  text?: string,
  className?: string,
): HTMLElementTagNameMap[K] {
  const result = document.createElement(tag);
  if (text !== undefined) result.textContent = text;
  if (className) result.className = className;
  return result;
}

function link(href: string, text: string): HTMLAnchorElement {
  const result = element("a", text, "plan-button");
  result.href = href;
  return result;
}

function archiveLink(orgId: string, child: ChildSummary, text: string): HTMLAnchorElement {
  const result = link(archivePath(orgId, child.childId), text);
  result.referrerPolicy = "same-origin";
  result.setAttribute("aria-label", `${text} · ${child.nickname}`);
  return result;
}

export function mayReadPlan(child: ChildSummary): boolean {
  return child.scopes?.some((scope) => scope === "plan.read" || scope === "plan.write") ?? false;
}

export function mayReadProgress(child: ChildSummary): boolean {
  return child.scopes?.includes("progress.read") ?? false;
}

function planText(reading: Reading<PlanSummary | null>): string {
  if (reading.kind !== "ready") return readingLabels[reading.kind];
  const plan = reading.data;
  if (!plan) return "暂无训练计划";
  return plan.version > 0
    ? `第 ${plan.version} 版 · ${planStates[plan.status]}`
    : planStates[plan.status];
}

function profileText(reading: Reading<Profile>): string {
  if (reading.kind !== "ready") return readingLabels[reading.kind];
  const profile = reading.data;
  if (!profile) return "暂无个体模型";
  if (profile.status === "revoked") return "模型授权已撤回";
  const status = profile.active ? "已启用" : profile.status === "disabled" ? "已停用" : "未启用";
  return `第 ${profile.version} 版 · ${status}`;
}

function cell(label: string, content: HTMLElement): HTMLDivElement {
  const result = element("div", undefined, "collab-children-cell");
  result.setAttribute("role", "cell");
  if (label) {
    const caption = element("span", label, "collab-children-cell-label");
    caption.setAttribute("aria-hidden", "true");
    result.append(caption);
  }
  result.append(content);
  return result;
}

export class ChildrenView {
  readonly org = control("collaboration-org", HTMLSelectElement);
  readonly group = control("collaboration-group", HTMLSelectElement);
  readonly picker = control("collaboration-child", HTMLSelectElement);
  readonly search = control("collaboration-search", HTMLInputElement);
  readonly more = control("collaboration-more", HTMLButtonElement);
  readonly retry = control("collaboration-retry", HTMLButtonElement);
  readonly detailRetry = control("collaboration-detail-retry", HTMLButtonElement);
  readonly status = control("collaboration-notice", HTMLElement);
  readonly listStatus = control("collaboration-list-status", HTMLElement);

  private readonly context = control("collaboration-context", HTMLElement);
  private readonly filters = control("collaboration-filters", HTMLElement);
  private readonly groupField = control("collaboration-group-field", HTMLElement);
  private readonly pickerField = control("collaboration-picker", HTMLElement);
  private readonly directory = control("collaboration-directory", HTMLElement);
  private readonly table = control("collaboration-list", HTMLElement);
  private readonly children = control("collaboration-rows", HTMLElement);
  private readonly details = control("collaboration-details", HTMLElement);
  private readonly selectionStatus = control("collaboration-selection-status", HTMLElement);
  private readonly profile = control("collaboration-profile", HTMLElement);
  private readonly progress = control("collaboration-progress", HTMLElement);
  private readonly related = control("collaboration-related", HTMLElement);
  private readonly relatedEmpty = control("collaboration-related-empty", HTMLElement);
  private readonly reports = control("collaboration-reports", HTMLElement);
  private readonly plan = control("collaboration-plan", HTMLElement);
  private readonly rows = new Map<string, ChildRow>();
  private modelStatus: HTMLElement | null = null;

  constructor(private readonly open: (childId: string) => void) {}

  links(address: ChildrenAddress): void {
    const back = overviewPath(address);
    const current = childrenPath(address);
    for (const id of ["collaboration-brand", "collaboration-overview", "collaboration-back"]) {
      control(id, HTMLAnchorElement).href = back;
    }
    control("collaboration-current", HTMLAnchorElement).href = current;
    control("collaboration-batches", HTMLAnchorElement).href = batchesPath(address);
    control("collaboration-tasks", HTMLAnchorElement).href = tasksPath({
      ...address,
      childId: null,
    });
    const request = new URL(tasksPath(address), location.origin);
    if (address.childId) request.searchParams.set("intent", "new");
    control("collaboration-followup", HTMLAnchorElement).href = request.pathname + request.search;
    control("collaboration-trends", HTMLAnchorElement).href =
      "/collaboration/trends" + new URL(back, location.origin).search;
    control("collaboration-account", HTMLAnchorElement).href =
      `/account?${new URLSearchParams({ next: current })}`;
  }

  clearOrganization(): void {
    this.filters.hidden = this.groupField.hidden = this.context.hidden = true;
    this.org.replaceChildren();
    this.group.replaceChildren();
    this.context.textContent = "";
    this.showDirectory(false);
  }

  organizations(ids: readonly string[], selected: string | null): void {
    this.org.replaceChildren(
      new Option("选择机构", ""),
      ...ids.map((id) => new Option(`机构 · ${id.slice(-8)}`, id)),
    );
    this.org.value = selected ?? "";
    this.filters.hidden = false;
  }

  organization(org: Organization, groupId: string | null): boolean {
    const group = org.groups.find((item) => item.groupId.toLowerCase() === groupId);
    const option = this.org.selectedOptions[0];
    if (option) option.textContent = org.name;
    this.group.replaceChildren(
      new Option("全部班组", ""),
      ...org.groups.map((item) => new Option(item.name, item.groupId.toLowerCase())),
    );
    if (groupId && !group) this.group.append(new Option("班组不可访问", groupId));
    this.group.value = groupId ?? "";
    this.groupField.hidden = false;
    this.context.hidden = false;
    this.context.textContent = group ? `${org.name} · ${group.name}` : org.name;
    return !groupId || group !== undefined;
  }

  showDirectory(show: boolean): void {
    this.pickerField.hidden = this.directory.hidden = this.details.hidden = !show;
  }

  listBusy(busy: boolean): void {
    this.more.disabled = busy;
    this.children.setAttribute("aria-busy", String(busy));
  }

  showRows(
    children: readonly ChildSummary[],
    cursor: string | null,
    selected: string | null,
    orgId: string | null,
  ): void {
    this.rows.clear();
    this.children.replaceChildren(
      ...(orgId ? children.map((child) => this.childRow(child, orgId)) : []),
    );
    this.picker.replaceChildren(
      new Option("选择儿童", ""),
      ...children.map((child) => new Option(child.nickname, child.childId.toLowerCase())),
    );
    this.picker.disabled = children.length === 0;
    this.table.hidden = children.length === 0;
    this.more.hidden = cursor === null;
    this.markSelected(selected);
  }

  markSelected(selected: string | null): void {
    this.picker.value = selected && this.rows.has(selected) ? selected : "";
    for (const [id, { button }] of this.rows) {
      button.setAttribute("aria-pressed", String(id === selected));
    }
  }

  rowSummary(childId: string, plan: Reading<PlanSummary | null>, model: Reading<Profile>): void {
    const row = this.rows.get(childId);
    if (!row) return;
    row.plan.textContent = planText(plan);
    row.model.textContent = profileText(model);
  }

  private childRow(child: ChildSummary, orgId: string): HTMLElement {
    const childId = child.childId.toLowerCase();
    const result = element("div", undefined, "collab-children-row");
    result.setAttribute("role", "row");
    const plan = element("span", mayReadPlan(child) ? readingLabels.loading : readingLabels.denied);
    const model = element(
      "span",
      mayReadProgress(child) ? readingLabels.loading : readingLabels.denied,
    );
    const button = element("button", child.nickname, "collab-children-select");
    button.type = "button";
    button.setAttribute("aria-label", `选择 ${child.nickname}`);
    button.addEventListener("click", () => this.open(childId));
    result.append(
      cell("姓名", button),
      cell("儿童编号", element("span", childId, "collab-children-id")),
      cell("当前计划", plan),
      cell("模型状态", model),
      cell("", archiveLink(orgId, child, "打开详情")),
    );
    this.rows.set(childId, { button, plan, model });
    return result;
  }

  clearDetails(message: string): void {
    this.profile.replaceChildren();
    this.progress.replaceChildren();
    this.reports.replaceChildren();
    this.plan.replaceChildren();
    this.modelStatus = null;
    this.profile.hidden =
      this.progress.hidden =
      this.related.hidden =
      this.detailRetry.hidden =
        true;
    this.relatedEmpty.hidden = false;
    this.selectionStatus.textContent = message;
  }

  showChild(child: ChildSummary, orgId: string): void {
    const icon = element("i", undefined, "ph-duotone ph-user");
    icon.setAttribute("aria-hidden", "true");
    const avatar = element("span", undefined, "collab-children-avatar");
    avatar.append(icon);
    const description = element("div");
    description.append(element("h3", child.nickname));
    description.append(element("p", child.childId, "collab-children-id plan-caption"));
    const heading = element("div", undefined, "collab-children-subject");
    heading.append(avatar, description);
    const fields = element("dl", undefined, "collab-children-facts");
    fields.append(
      element("dt", "年龄"),
      element("dd", child.ageYears === null ? "未登记" : `${child.ageYears} 岁`),
    );
    const scopes = ["儿童档案"];
    if (mayReadProgress(child)) scopes.push("训练进度");
    if (mayReadPlan(child)) scopes.push("训练计划");
    if (child.scopes?.includes("report.read")) scopes.push("评估报告");
    fields.append(element("dt", "授权范围"), element("dd", scopes.join("、")));
    this.modelStatus = element("dd", readingLabels.loading);
    this.modelStatus.setAttribute("role", "status");
    fields.append(element("dt", "个体模型"), this.modelStatus);
    const archive = archiveLink(orgId, child, "查看儿童档案");
    this.profile.replaceChildren(heading, fields, archive);
    this.selectionStatus.textContent = "";
    this.profile.hidden = this.related.hidden = false;
    this.relatedEmpty.hidden = true;
    this.showReports({ kind: "loading" }, orgId, child.childId);
    this.showPlan({ kind: "loading" });
    this.showProgress({ kind: "loading" });
  }

  focusSummary(): void {
    control("collaboration-summary-title", HTMLElement).focus();
  }

  showProfile(reading: Reading<Profile>): void {
    if (this.modelStatus) this.modelStatus.textContent = profileText(reading);
  }

  showPlan(reading: Reading<PlanSummary | null>): void {
    this.plan.replaceChildren(element("p", planText(reading)));
    if (reading.kind !== "ready" || !reading.data) return;
    const plan = reading.data;
    const link = element("a", "打开计划管理", "plan-button");
    link.href = control("collaboration-batches", HTMLAnchorElement).href;
    this.plan.append(element("p", `${plan.startDate} 至 ${plan.endDate}`, "plan-caption"), link);
  }

  showProgress(reading: Reading<Progress>): void {
    this.progress.hidden = false;
    this.progress.replaceChildren(element("h3", "训练进度"));
    if (reading.kind !== "ready") {
      const notice = element("p", readingLabels[reading.kind], "plan-caption");
      notice.setAttribute("role", "status");
      this.progress.append(notice);
      return;
    }
    const { period, metrics } = reading.data;
    const fields = element("dl", undefined, "collab-children-facts");
    for (const metric of metrics) {
      if (metric.key !== "trainingCompletionRate" && metric.key !== "trainingDuration") continue;
      const value = metricText(metric);
      const count =
        metric.key === "trainingCompletionRate" &&
        metric.numerator !== null &&
        metric.denominator !== null
          ? `（完成 ${metric.numerator} / 应完成 ${metric.denominator} 项）`
          : "";
      fields.append(
        element("dt", metric.key === "trainingDuration" ? "有效训练时长" : "训练完成率"),
        element("dd", value + count),
      );
    }
    this.progress.append(
      element("p", `${period.start} 至 ${period.end} · ${period.timezone}`, "plan-caption"),
      fields,
    );
  }

  showReports(reading: Reading<Reports>, orgId: string, childId: string): void {
    this.reports.replaceChildren();
    if (reading.kind !== "ready" || reading.data.reports.length === 0) {
      const text = reading.kind === "ready" ? "暂无已签发报告" : readingLabels[reading.kind];
      this.reports.append(element("p", text, "plan-caption"));
      return;
    }
    const list = element("ul", undefined, "collab-children-report-list");
    for (const item of reading.data.reports) {
      const row = element("li");
      const description = element("div");
      const title = `${item.title} · 第 ${item.version} 版`;
      description.append(
        element("strong", title),
        element("p", `${item.period.start} 至 ${item.period.end}`, "plan-caption"),
      );
      row.append(description);
      const report = link(
        reportPath({ orgId, childId, reportVersionId: item.reportVersionId }),
        "查看报告",
      );
      report.setAttribute("aria-label", `查看报告 ${title}`);
      row.append(report);
      list.append(row);
    }
    this.reports.append(list);
    if (reading.data.hasMore) {
      this.reports.append(element("p", "可在报告页查看更早的签发版本。", "plan-caption"));
    }
  }
}
