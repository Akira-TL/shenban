import { guardianHomePath } from "../guardian-home/routes.ts";
import { reportVersionPath } from "../parent-reports/navigation.ts";
import { workspacePath } from "../plans/navigation.ts";
import type { ChildChoice } from "../recognition-profile/access.ts";
import { taskStatusLabels, type TaskInstance } from "../training-delivery/contracts.ts";
import { ranges, type Metric, type MetricKey, type Overview, type Range } from "./contracts.ts";
import { metricText, updatedText } from "./format.ts";
import { childPath } from "./selection.ts";

function control<T extends HTMLElement>(id: string, kind: new () => T): T {
  const element = document.getElementById(`overview-${id}`);
  if (!(element instanceof kind)) throw new Error(`家长首页缺少控件 ${id}`);
  return element;
}

function taskRow(task: TaskInstance): HTMLLIElement {
  const row = document.createElement("li");
  const name = document.createElement("span");
  name.className = "overview-task-name";
  name.textContent = task.name;
  const status = document.createElement("span");
  status.className = "overview-task-status";
  status.dataset.status = task.status;
  status.textContent = taskStatusLabels[task.status];
  row.append(name, status);
  return row;
}

function serviceNote(link: HTMLAnchorElement, text: string): HTMLParagraphElement {
  const note = document.createElement("p");
  note.className = "overview-service-note";
  note.textContent = text;
  link.before(note);
  return note;
}

export class OverviewView {
  private readonly picker = control("picker", HTMLDialogElement);
  private readonly openers = [
    ...document.querySelectorAll<HTMLButtonElement>("button[data-picker]"),
  ];
  private readonly options = control("children", HTMLUListElement);
  private readonly childName = control("child-name", HTMLElement);
  private readonly filters = control("ranges", HTMLDivElement);
  private readonly periods = [
    ...this.filters.querySelectorAll<HTMLButtonElement>("button[data-range]"),
  ];
  private readonly feedback = control("feedback", HTMLDivElement);
  private readonly message = control("notice", HTMLParagraphElement);
  private readonly retry = control("retry", HTMLButtonElement);
  private readonly account = control("account", HTMLAnchorElement);
  private readonly metrics: Record<MetricKey, HTMLParagraphElement> = {
    trainingCompletionRate: control("rate", HTMLParagraphElement),
    trainingDuration: control("duration", HTMLParagraphElement),
    pronunciationClarity: control("clarity", HTMLParagraphElement),
    expressionAbility: control("expression", HTMLParagraphElement),
  };
  private readonly summary = control("data", HTMLDivElement);
  private readonly period = control("period", HTMLParagraphElement);
  private readonly completionChild = document.createElement("p");
  private readonly count = control("count", HTMLParagraphElement);
  private readonly ring = control("ring", HTMLDivElement);
  private readonly old = control("old", HTMLElement);
  private readonly updated = control("updated", HTMLTimeElement);
  private readonly today = control("today", HTMLTimeElement);
  private readonly todayLink = control("today-link", HTMLAnchorElement);
  private readonly taskEmpty = control("task-empty", HTMLParagraphElement);
  private readonly tasks = control("task-list", HTMLUListElement);
  private readonly plan = control("plan", HTMLDivElement);
  private readonly planLink = control("plan-link", HTMLAnchorElement);
  private readonly goal = control("goal", HTMLParagraphElement);
  private readonly services = control("services", HTMLDivElement);
  private readonly manage = control("manage", HTMLAnchorElement);
  private readonly records = control("records", HTMLAnchorElement);
  private readonly report = control("report", HTMLAnchorElement);
  private readonly reportLabel = control("report-label", HTMLSpanElement);
  private readonly reportNote = serviceNote(this.report, "记录孩子的日常表现");
  private readonly reports = control("reports", HTMLAnchorElement);
  private readonly trends = control("trends", HTMLAnchorElement);
  private readonly expressionTrends = control("expression-trends", HTMLAnchorElement);
  private readonly analysis = control("analysis", HTMLAnchorElement);
  private readonly home = control("home", HTMLAnchorElement);
  private readonly training = control("training", HTMLAnchorElement);
  private readonly messages = control("messages", HTMLAnchorElement);
  private readonly me = control("me", HTMLAnchorElement);

  constructor(
    choose: (childId: string) => void,
    change: (range: Range) => void,
    reload: () => void,
  ) {
    const greetingNote = document.createElement("p");
    greetingNote.className = "overview-greeting-note";
    greetingNote.textContent = "一起陪伴孩子更好表达！";
    control("greeting", HTMLHeadingElement).after(greetingNote);

    const ringCaption = document.createElement("span");
    ringCaption.className = "overview-ring-caption";
    ringCaption.textContent = "完成率";
    ringCaption.setAttribute("aria-hidden", "true");
    this.ring.removeAttribute("aria-hidden");
    this.ring.replaceChildren(this.metrics.trainingCompletionRate, ringCaption);
    this.completionChild.className = "overview-muted";
    this.count.before(this.completionChild);

    serviceNote(this.manage, "切换或修改儿童档案");
    const taskCard = this.tasks.closest(".overview-task-card");
    if (taskCard) this.services.after(taskCard);

    for (const opener of this.openers)
      opener.addEventListener("click", () => this.picker.showModal());
    this.options.addEventListener("click", (event) => {
      if (!(event.target instanceof Element)) return;
      const button = event.target.closest<HTMLButtonElement>("button[data-child-id]");
      if (!button?.dataset.childId) return;
      this.picker.close();
      choose(button.dataset.childId);
    });
    for (const button of this.periods) {
      const range = Number(button.dataset.range);
      if (range === 1 || range === 7 || range === 30) {
        button.addEventListener("click", () => change(range));
      }
    }
    this.retry.addEventListener("click", reload);
    control("refresh", HTMLButtonElement).addEventListener("click", reload);
  }

  setDirectory(children: readonly ChildChoice[], verified = true): void {
    for (const opener of this.openers) opener.disabled = children.length === 0;
    if (children.length === 0 && this.picker.open) this.picker.close();
    this.options.replaceChildren(
      ...children.map((child) => {
        const entry = document.createElement("li");
        const button = document.createElement("button");
        button.type = "button";
        button.dataset.childId = child.childId;
        button.textContent = child.nickname;
        entry.append(button);
        return entry;
      }),
    );
    this.services.hidden = !verified;
  }

  setChild(child: ChildChoice | null): void {
    const childId = child?.childId ?? null;
    const childText = child ? `当前儿童 · ${child.nickname}` : "";
    this.childName.textContent = childText || "选择孩子";
    this.completionChild.textContent = childText;
    for (const option of this.options.querySelectorAll<HTMLButtonElement>("button")) {
      if (option.dataset.childId === childId) option.setAttribute("aria-current", "true");
      else option.removeAttribute("aria-current");
    }
    this.filters.hidden = childId === null;
    this.home.href = childPath("/parent", childId);
    const training = childPath("/parent/training", childId);
    this.training.href = training;
    this.reports.href = childPath("/parent/reports", childId);
    this.showFeedbackReport();
    this.messages.href = childPath("/parent/messages", childId);
    this.me.href = guardianHomePath(childId);
    this.manage.href = childPath("/children", childId);
    if (childId) {
      this.todayLink.href = training;
      this.records.href = childPath("/expression-records", childId);
    } else {
      this.todayLink.removeAttribute("href");
      this.records.removeAttribute("href");
    }
  }

  setRange(range: Range): void {
    for (const button of this.periods) {
      button.setAttribute("aria-pressed", String(Number(button.dataset.range) === range));
    }
  }

  notice(text: string, action?: "retry" | "account"): void {
    this.message.textContent = text;
    this.retry.hidden = action !== "retry";
    this.account.hidden = action !== "account";
    this.feedback.hidden = text.length === 0;
  }

  clearOverview(): void {
    this.summary.hidden = true;
    for (const field of Object.values(this.metrics)) field.textContent = "";
    this.period.textContent = this.count.textContent = "";
    this.ring.style.removeProperty("--rate");
    for (const time of [this.updated, this.today]) {
      time.textContent = "";
      time.removeAttribute("datetime");
    }
    this.tasks.replaceChildren();
    this.planLink.removeAttribute("href");
    this.trends.removeAttribute("href");
    this.expressionTrends.removeAttribute("href");
    this.analysis.removeAttribute("href");
    this.planLink.textContent = this.goal.textContent = "";
    this.showFeedbackReport();
  }

  showOverview(data: Overview, range: Range, stale: boolean): void {
    const { start, end, timezone } = data.period;
    const dates = start === end ? start : `${start} 至 ${end}`;
    const query = new URLSearchParams({ childId: data.childId, start, end });
    this.trends.href = this.expressionTrends.href = `/parent/trends?${query}`;
    this.analysis.href = `/parent/analysis?${query}`;
    this.showFeedbackReport(data);
    this.period.textContent = `${ranges[range]} · ${dates} · ${timezone}`;
    this.old.hidden = !stale;
    this.updated.dateTime = data.updatedAt;
    this.updated.textContent = updatedText(data.updatedAt, timezone);
    this.today.dateTime = data.today;
    this.today.textContent = data.today;
    for (const metric of data.metrics) this.renderMetric(metric);
    this.tasks.replaceChildren(...data.todayTasks.map(taskRow));
    this.taskEmpty.hidden = data.todayTasks.length > 0;
    this.plan.hidden = data.activePlan === null;
    if (data.activePlan) {
      const { planVersionId, version, goal } = data.activePlan;
      this.planLink.href = workspacePath("/parent/training", data.childId, null, planVersionId);
      this.planLink.textContent = `生效计划 · 第 ${version} 版`;
      this.goal.textContent = goal;
    }
    this.summary.hidden = false;
  }

  private showFeedbackReport(data?: Overview): void {
    const available = data?.reportStatus === "available";
    this.report.href = available
      ? reportVersionPath(data.childId, data.recentReportId)
      : (this.reports.getAttribute("href") ?? "/parent/reports");
    this.reportLabel.textContent = available ? "查看已签发报告" : "查看家庭观察";
    this.reportNote.textContent = available ? "本周期成长报告已签发" : "记录孩子的日常表现";
  }

  private renderMetric(metric: Metric): void {
    const field = this.metrics[metric.key];
    field.textContent = metricText(metric);
    field.dataset.empty = String(metric.value === null);
    if (metric.key !== "trainingCompletionRate") return;
    const { numerator, denominator } = metric;
    this.ring.dataset.empty = String(metric.value === null);
    this.ring.style.setProperty("--rate", `${(metric.value ?? 0) * 3.6}deg`);
    this.count.hidden = numerator === null || !denominator;
    if (!this.count.hidden) this.count.textContent = `已完成 ${numerator}／${denominator} 项`;
  }
}
