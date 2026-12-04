import { control } from "../plans/navigation.ts";
import {
  reportScoreLabels,
  reportScoreMethodLabel,
  type ReportScore,
  type ReportScoreSource,
  type ReportStatus,
  type ReportVersion,
} from "../professional-reports/contracts.ts";

const statusNames: Record<ReportStatus, string> = {
  draft: "草稿",
  in_review: "复核中",
  returned: "已退回",
  approved: "已批准",
  signed: "已签发",
};

const heading = control("report-heading", HTMLElement);
const status = control("report-status", HTMLElement);
const scale = control("report-scale", HTMLElement);
const scores = control("report-scores", HTMLElement);
const source = control("report-source", HTMLElement);
const conclusion = control("report-conclusion", HTMLElement);
const returned = control("report-returned", HTMLElement);
const reason = control("report-return-reason", HTMLElement);
const record = control("report-record", HTMLElement);

export function reportTime(value: string, timezone: string): string {
  try {
    return new Intl.DateTimeFormat("zh-CN", {
      timeZone: timezone,
      dateStyle: "medium",
      timeStyle: "short",
    }).format(new Date(value));
  } catch {
    return value;
  }
}

export function periodLabel(start: string, end: string, tz: string): string {
  return `${start === end ? start : `${start} 至 ${end}`} · ${tz}`;
}

export function showReportStatus(element: HTMLElement, value: ReportStatus): void {
  element.dataset.status = value;
  element.textContent = statusNames[value];
}

function definitions(element: HTMLElement, values: readonly [string, string | null][]): void {
  element.replaceChildren();
  for (const [label, value] of values) {
    if (value === null) continue;
    const term = document.createElement("dt");
    const definition = document.createElement("dd");
    term.textContent = label;
    definition.textContent = value;
    element.append(term, definition);
  }
}

function scoreCard(score: ReportScore, scoreSource: ReportScoreSource): HTMLElement {
  const element = document.createElement("div");
  const label = document.createElement("p");
  const value = document.createElement("p");
  const unit = document.createElement("small");
  const detail = document.createElement("dl");
  element.className = "report-score-summary";
  label.textContent = reportScoreLabels[score.key];
  value.className = "report-score-value";
  unit.textContent = "分";
  value.append(String(score.value), unit);
  detail.className = "assessment-summary";
  definitions(detail, [
    ["计分方式", reportScoreMethodLabel(score, scoreSource)],
    ["样本数", String(score.sampleCount)],
    ["计算分子 / 分母", `${score.numerator} / ${score.denominator}`],
    ["计分周期", periodLabel(score.period.start, score.period.end, score.period.timezone)],
    ["计算版本", score.calculationVersion],
    ["分数更新时间", reportTime(score.updatedAt, score.period.timezone)],
  ]);
  element.append(label, value, detail);
  return element;
}

export function paintReport(report: ReportVersion | null): void {
  heading.textContent = report ? `第 ${report.version} 版 · 修订 ${report.revision}` : "";
  if (report) showReportStatus(status, report.status);
  else status.textContent = "";
  conclusion.textContent = report ? (report.conclusion ?? "尚未填写专业结论。") : "";
  const returnReason = report?.returnReason ?? null;
  returned.hidden = returnReason === null;
  reason.textContent = returnReason ?? "";
  if (!report) {
    scores.replaceChildren();
    scale.textContent = "";
    source.replaceChildren();
    record.replaceChildren();
    return;
  }
  const { scoreSource, period } = report;
  const timestamp = (value: string | null) => (value ? reportTime(value, period.tz) : null);
  scale.textContent = `${scoreSource.scaleTitle} · 量表第 ${scoreSource.version} 版`;
  if (report.scores.length === 0) scores.textContent = "该报告版本未返回量表分数。";
  else scores.replaceChildren(...report.scores.map((score) => scoreCard(score, scoreSource)));
  definitions(source, [
    ["评估编号", report.assessmentId],
    ["量表标识", scoreSource.scaleId],
    ["量表版本标识", scoreSource.scaleVersionId],
    ["量表审核凭据", scoreSource.reviewRef],
    ["评估完成时间", timestamp(scoreSource.completedAt)],
  ]);
  definitions(record, [
    ["报告周期", periodLabel(period.start, period.end, period.tz)],
    ["版本标识", report.reportVersionId],
    ["编写人", report.authorId],
    ["提交人", report.submittedBy],
    ["复核人", report.reviewedBy],
    ["复核时间", timestamp(report.reviewedAt)],
    ["签发人", report.signedBy],
    ["签发时间", timestamp(report.signedAt)],
    ["签发通知事件", report.notificationEventId],
  ]);
}
