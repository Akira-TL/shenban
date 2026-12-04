import { sameId } from "../grants/api/primitives.ts";
import { dayInZone } from "../parent-overview/contracts.ts";
import { readTrends, TrendsError } from "../parent-trends/api.ts";
import { TrendChart } from "../parent-trends/chart.ts";
import type { Trends } from "../parent-trends/contracts.ts";
import { relativeQuery } from "../parent-trends/dates.ts";
import { control } from "../plans/navigation.ts";
import type { ReportVersion } from "../professional-reports/contracts.ts";
import { verifyReportReadScope, type ReportContext } from "./scope.ts";

const ranges = ["30d", "3m"] as const;
type TrendRange = (typeof ranges)[number];
const metrics = ["pronunciationClarity", "expressionAbility"] as const;

export async function readReportTrends(
  context: ReportContext,
  report: ReportVersion,
  range: TrendRange,
  signal: AbortSignal,
): Promise<Trends> {
  const current = AbortSignal.any([context.signal, signal]);
  const { end, tz } = report.period;
  const assessmentDay = dayInZone(Date.parse(report.scoreSource.completedAt), tz);
  const cutoff = assessmentDay < end ? assessmentDay : end;
  const query = { ...relativeQuery(range, cutoff, tz), granularity: "week" } as const;
  const data = await readTrends(context.scope.childId, current, query, metrics, {
    orgId: context.scope.orgId,
    reportVersionId: report.reportVersionId,
    timezone: tz,
  }).catch(async (error: unknown) => {
    current.throwIfAborted();
    if (error instanceof TrendsError && [401, 403, 404, 410].includes(error.status))
      await verifyReportReadScope(context, report, current);
    throw error;
  });
  await verifyReportReadScope(context, report, current);
  current.throwIfAborted();
  return data;
}

export class ReportTrends {
  private readonly panel = control("report-trends", HTMLElement);
  private readonly period = control("report-trends-period", HTMLElement);
  private readonly notice = control("report-trends-notice", HTMLElement);
  private readonly retry = control("report-trends-retry", HTMLButtonElement);
  private readonly plot = control("report-trends-chart", HTMLElement);
  private readonly chart = new TrendChart(this.plot);
  private readonly presets = ranges.map((range) => ({
    range,
    button: control(`report-trends-${range}`, HTMLButtonElement),
  }));
  private selection: { context: ReportContext; report: ReportVersion } | null = null;
  private request: AbortController | null = null;
  private range: TrendRange = "30d";

  constructor(private readonly rejectAccess: (error: unknown) => boolean) {
    for (const { range, button } of this.presets) {
      button.addEventListener("click", () => {
        if (range === this.range) return;
        this.range = range;
        void this.load();
      });
    }
    this.retry.addEventListener("click", () => void this.load());
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) this.resetPlot();
      else if (this.selection) void this.load();
    });
  }

  show(context: ReportContext, report: ReportVersion): void {
    const changed =
      this.selection?.context !== context ||
      !sameId(this.selection.report.reportVersionId, report.reportVersionId);
    if (changed) this.range = "30d";
    this.selection = { context, report };
    this.panel.hidden = false;
    void this.load(changed);
  }

  clear(): void {
    this.selection = null;
    this.range = "30d";
    this.resetPlot(true);
    this.panel.hidden = true;
  }

  private resetPlot(resetMetric = false): void {
    this.request?.abort();
    this.request = null;
    this.chart.clear(resetMetric);
    this.plot.setAttribute("aria-busy", "false");
    this.period.textContent = this.notice.textContent = "";
    this.retry.hidden = true;
  }

  private async load(resetMetric = false): Promise<void> {
    this.resetPlot(resetMetric);
    const selected = this.selection;
    if (!selected || selected.context.signal.aborted || document.hidden) return;
    const { context, report } = selected;
    const request = new AbortController();
    this.request = request;
    for (const { range, button } of this.presets)
      button.setAttribute("aria-pressed", String(range === this.range));
    this.plot.setAttribute("aria-busy", "true");
    this.notice.textContent = "正在读取本报告的能力趋势…";
    try {
      const data = await readReportTrends(context, report, this.range, request.signal);
      if (this.request !== request || context.signal.aborted) return;
      const { start, end, timezone } = data.period;
      this.chart.show(data);
      this.period.textContent = `${start} 至 ${end}（${timezone}）`;
      this.notice.textContent = "";
    } catch (error) {
      if (this.request !== request || context.signal.aborted || this.rejectAccess(error)) return;
      this.chart.clear();
      this.notice.textContent = "暂时无法读取本报告的能力趋势。";
      this.retry.hidden = false;
    } finally {
      if (this.request === request) {
        this.request = null;
        this.plot.setAttribute("aria-busy", "false");
      }
    }
  }
}
