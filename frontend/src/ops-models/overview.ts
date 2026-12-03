import { isObject } from "../grants/api/primitives.ts";
import { metricSections } from "../ops-monitoring/metrics.ts";
import {
  button,
  card,
  element,
  labelled,
  link,
  live,
  message,
  mount,
  pathFor,
  request,
  row,
} from "./workspace.ts";
import type { Context, Page } from "./workspace.ts";

function known(value: unknown): string {
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? value.toLocaleString("zh-CN", { maximumFractionDigits: 2 })
    : "未知";
}

function page(context: Context): void {
  const filter = card("运行范围");
  const environment = element("input");
  environment.placeholder = "已授权的环境标识";
  environment.maxLength = 40;
  const notice = live("选择环境后读取运行数据。");
  const grid = element("div", "", "ops-grid");
  const metrics = element("div", "", "ops-grid");
  const points: readonly [string, string, Page][] = [
    ["onlineModelCount", "在线模型版本", "models"],
    ["trainingRunCount", "训练任务", "training"],
    ["eligibleSampleCount", "可用样本", "datasets"],
    ["requestCount", "近 24 小时请求", "logs"],
  ];
  const links = row(link("服务与识别监控", pathFor("monitoring", context.orgId)));
  let serial = 0;
  function draw(counts?: object): void {
    grid.replaceChildren(
      ...points.map(([field, label, target]) => {
        const item = card(label);
        item.append(
          element("p", known(isObject(counts) ? counts[field] : null), "ops-metric"),
          link("查看详情", pathFor(target, context.orgId)),
        );
        return item;
      }),
    );
  }
  async function load(): Promise<void> {
    const selected = environment.value.trim();
    const current = ++serial;
    draw();
    metrics.replaceChildren();
    if (!/^[a-z][a-z0-9_-]{0,39}$/.test(selected)) {
      notice.textContent = "请输入有效的环境标识。";
      return;
    }
    notice.textContent = "正在读取已授权环境的运行数据…";
    const end = new Date();
    const start = new Date(end.getTime() - 86_400_000);
    try {
      const { data } = await request(
        context,
        `/ops/metrics?${new URLSearchParams({
          environment: selected,
          start: start.toISOString(),
          end: end.toISOString(),
          granularity: "hour",
        })}`,
      );
      if (current !== serial || context.signal.aborted) return;
      if (!isObject(data) || data.status !== "available" || !isObject(data.overview)) {
        notice.textContent = "当前环境的运行指标暂时无法核验。";
        return;
      }
      draw(data.overview);
      metrics.replaceChildren(...metricSections(data));
      const instances = known(data.overview.deploymentInstanceCount);
      notice.textContent = `已读取指定窗口；部署实例 ${instances}。`;
    } catch (error) {
      if (current === serial && !context.recover(error)) notice.textContent = message(error);
    }
  }
  filter.append(
    row(
      labelled("环境", environment),
      button("读取运行数据", () => void load(), true),
    ),
    notice,
  );
  draw();
  context.root.append(filter, grid, metrics, links);
}

mount("overview", "ops.monitoring.read", page);
