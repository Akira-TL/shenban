import type { Period } from "../parent-overview/contracts.ts";
import { PlanError } from "../plans/api.ts";
import {
  readReports,
  readReportVersion,
  type ReportPage,
  type ReportVersion,
} from "../professional-reports/api.ts";
import { reportScoreLabels, reportScoreMethodLabel } from "../professional-reports/contracts.ts";
import { ReportExportDialog } from "../professional-reports/export/dialog.ts";
import type { ChildChoice } from "../recognition-profile/access.ts";
import { weeks, type Week } from "./contracts.ts";
import { reportVersionPath } from "./navigation.ts";
import { control } from "./view.ts";

export type ReportTarget =
  { readonly reportVersionId: string } | { readonly period: Period; readonly week: Week };

interface Access {
  readonly child: ChildChoice;
  readonly requesterId: string;
  readonly signal: AbortSignal;
  readonly current: () => boolean;
  readonly verify: () => Promise<boolean>;
  readonly csrf: (signal: AbortSignal) => Promise<string>;
  readonly reject: (error: unknown) => boolean;
}

interface Selection {
  readonly target: ReportTarget;
  readonly access: Access;
  readonly versions: Set<string>;
  readonly cursors: Set<string>;
  cursor: string | null;
  loading: boolean;
}

function paragraph(text: string, className = "reports-muted"): HTMLParagraphElement {
  const value = document.createElement("p");
  value.className = className;
  value.textContent = text;
  return value;
}

function periodText(start: string, end: string, timezone: string): string {
  return `${start === end ? start : `${start} 至 ${end}`} · ${timezone}`;
}

function signedTime(value: string, timezone: string): HTMLTimeElement {
  const time = document.createElement("time");
  time.dateTime = value;
  time.textContent = new Intl.DateTimeFormat("zh-CN", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: timezone,
  }).format(new Date(value));
  return time;
}

function reportCard(
  version: ReportVersion,
  exact: boolean,
  button: HTMLButtonElement,
): HTMLLIElement {
  const { period, scoreSource, signedAt } = version;
  const item = document.createElement("li");
  item.className = "reports-record reports-professional-record";
  item.dataset.reportVersionId = version.reportVersionId;
  const title = document.createElement("h3");
  title.textContent = scoreSource.scaleTitle;
  const issued = paragraph(`第 ${version.version} 版 · 已签发`);
  if (signedAt) issued.append(" · ", signedTime(signedAt, period.tz));
  item.append(
    title,
    issued,
    paragraph(`评估周期 ${periodText(period.start, period.end, period.tz)}`),
  );

  for (const score of version.scores) {
    const label = reportScoreLabels[score.key];
    const method = reportScoreMethodLabel(score, scoreSource);
    const details = document.createElement("details");
    const summary = document.createElement("summary");
    summary.textContent = `${label} ${score.value} 分 · ${score.sampleCount} 条有效评分`;
    details.append(
      summary,
      paragraph(`量表第 ${scoreSource.version} 版 · ${method}`),
      paragraph(`分子 ${score.numerator} · 分母 ${score.denominator}`),
      paragraph(`计算版本 ${score.calculationVersion}`),
    );
    const updated = paragraph("更新时间 ");
    updated.append(signedTime(score.updatedAt, score.period.timezone));
    details.append(updated);
    item.append(details);
  }
  if (version.scores.length === 0) item.append(paragraph("此版本未提供评估分数。"));

  const conclusion = document.createElement("h4");
  conclusion.textContent = "专业结论";
  conclusion.className = "reports-conclusion-title";
  item.append(
    conclusion,
    paragraph(version.conclusion ?? "此版本未记录专业结论。", "reports-observation-text"),
  );
  const actions = document.createElement("div");
  actions.className = "reports-report-actions";
  if (!exact) {
    const link = document.createElement("a");
    link.className = "reports-action";
    link.textContent = "查看签发版本";
    link.href = reportVersionPath(version.childId, version.reportVersionId);
    link.setAttribute("aria-label", `查看${scoreSource.scaleTitle}第 ${version.version} 版`);
    actions.append(link);
  }
  actions.append(button);
  item.append(actions);
  return item;
}

export class SignedReports {
  private readonly section = control("professional", HTMLElement);
  private readonly title = control("professional-title", HTMLHeadingElement);
  private readonly child = control("professional-child", HTMLParagraphElement);
  private readonly status = control("professional-status", HTMLParagraphElement);
  private readonly list = control("professional-list", HTMLUListElement);
  private readonly more = control("professional-more", HTMLButtonElement);
  private selection: Selection | null = null;
  private exportDialog: ReportExportDialog | null = null;

  constructor() {
    this.more.addEventListener("click", () => {
      const selection = this.selection;
      if (selection?.cursor) void this.read(selection, selection.cursor);
    });
  }

  clear(): void {
    this.selection = null;
    this.exportDialog?.clear();
    this.section.hidden = this.child.hidden = this.more.hidden = true;
    this.child.textContent = this.status.textContent = "";
    this.list.replaceChildren();
  }

  show(target: ReportTarget, access: Access): void {
    this.clear();
    const selection: Selection = {
      target,
      access,
      versions: new Set(),
      cursors: new Set(),
      cursor: null,
      loading: false,
    };
    this.selection = selection;
    if ("reportVersionId" in target) {
      this.child.hidden = false;
      this.child.textContent = `当前孩子 · ${access.child.nickname}`;
    }
    this.section.hidden = false;
    void this.read(selection, null);
  }

  private current(selection: Selection): boolean {
    return this.selection === selection && selection.access.current();
  }

  private exportButton(selection: Selection, version: ReportVersion): HTMLButtonElement {
    const button = document.createElement("button");
    button.className = "reports-action";
    button.type = "button";
    button.textContent = "导出报告";
    button.setAttribute("aria-haspopup", "dialog");
    button.addEventListener("click", () => {
      if (!this.current(selection) || !button.isConnected || version.status !== "signed") return;
      const { child, requesterId, signal, csrf } = selection.access;
      if (!this.exportDialog) {
        const dialog = document.getElementById("report-export-dialog");
        if (!(dialog instanceof HTMLDialogElement)) throw new Error("成长报告缺少导出弹层");
        this.exportDialog = new ReportExportDialog(dialog);
      }
      this.exportDialog.open(
        {
          childId: child.childId,
          reportVersionId: version.reportVersionId,
          version: version.version,
          label: `${child.nickname} · ${version.scoreSource.scaleTitle} · 第 ${version.version} 版（已签发）`,
          requesterId,
          signal,
          csrf,
        },
        button,
      );
    });
    return button;
  }

  private async page(selection: Selection, cursor: string | null): Promise<ReportPage> {
    const { access, target } = selection;
    const { childId } = access.child;
    const { signal } = access;
    if ("reportVersionId" in target) {
      const report = await readReportVersion(target.reportVersionId, { childId, signal });
      return { reports: [report], nextCursor: null };
    }
    const { start, end } = target.period;
    const page = await readReports(childId, { start, end, status: "signed", cursor, signal });
    if (page.reports.some(({ period }) => period.end < start || period.start > end)) {
      throw new PlanError("签发报告与所选周期不一致。");
    }
    return page;
  }

  private async read(selection: Selection, cursor: string | null): Promise<void> {
    if (selection.loading || !this.current(selection)) return;
    selection.loading = true;
    const { access, target } = selection;
    const exact = "reportVersionId" in target;
    this.more.setAttribute("aria-disabled", "true");
    this.status.textContent = cursor ? "正在加载更多报告…" : "正在读取已签发报告…";
    try {
      const page = await this.page(selection, cursor);
      if (!this.current(selection) || !(await access.verify()) || !this.current(selection)) return;
      if (page.nextCursor && selection.cursors.has(page.nextCursor)) {
        throw new PlanError("无法继续读取报告列表。");
      }
      const cards = new Map<string, HTMLLIElement>();
      for (const version of page.reports) {
        const id = version.reportVersionId.toLowerCase();
        if (selection.versions.has(id) || cards.has(id)) continue;
        cards.set(id, reportCard(version, exact, this.exportButton(selection, version)));
      }
      this.list.append(...cards.values());
      for (const id of cards.keys()) selection.versions.add(id);
      selection.cursor = page.nextCursor;
      if (page.nextCursor) selection.cursors.add(page.nextCursor);
      this.more.hidden = page.nextCursor === null;
      this.status.textContent =
        !exact && selection.versions.size === 0
          ? `${weeks[target.week]}暂无已签发的专业报告。`
          : "";
      if (this.more.hidden && document.activeElement === this.more) this.title.focus();
    } catch (error) {
      if (!this.current(selection) || access.reject(error)) return;
      if (error instanceof PlanError && [403, 404, 410].includes(error.status ?? 0)) {
        this.exportDialog?.clear();
        this.list.replaceChildren();
        selection.versions.clear();
        selection.cursor = null;
        this.more.hidden = true;
        this.status.textContent = "当前无权查看所选报告，或报告已不可用。";
      } else {
        this.status.textContent = cursor
          ? "暂时无法加载更多报告，请重试。"
          : "暂时无法读取签发报告，请核对链接或刷新页面。";
      }
    } finally {
      selection.loading = false;
      if (this.current(selection)) this.more.removeAttribute("aria-disabled");
    }
  }
}
