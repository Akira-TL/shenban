import { OverviewError, readOrganizationOverview } from "../../parent-overview/api.ts";

const percent = new Intl.NumberFormat("zh-CN", { style: "percent", maximumFractionDigits: 1 });

export async function showChildTrainingSummary(
  container: HTMLElement,
  orgId: string,
  childId: string,
  signal: AbortSignal,
): Promise<void> {
  if (signal.aborted) return;
  container.textContent = "正在读取训练完成情况…";
  try {
    const overview = await readOrganizationOverview(orgId, childId, signal);
    signal.throwIfAborted();
    const metric = overview.metrics.find((item) => item.key === "trainingCompletionRate");
    if (!metric || metric.numerator === null || metric.denominator === null)
      throw new OverviewError();
    const result = metric.denominator
      ? `完成 ${metric.numerator} / ${metric.denominator} 项 · ${percent.format(metric.numerator / metric.denominator)}`
      : "本周期暂无计划任务";
    container.textContent = `${result} · ${overview.period.start} 至 ${overview.period.end}`;
  } catch (error) {
    if (signal.aborted) return;
    container.textContent =
      error instanceof OverviewError && [401, 403, 404].includes(error.status)
        ? "当前权限无法读取该儿童的训练完成情况。"
        : "训练完成情况暂时无法核对。";
  }
}
