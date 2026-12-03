import { isObject, isTimestamp, isUuid } from "../grants/api/primitives.ts";
import {
  button,
  card,
  date,
  element,
  labelled,
  link,
  live,
  message,
  mount,
  OpsError,
  pathFor,
  request,
  row,
  writer,
} from "../ops-models/workspace.ts";
import type { Context } from "../ops-models/workspace.ts";
import { mountDeadLetters } from "./dead-letters.ts";
import { servicePicker, services, windowFields } from "./filters.ts";
import type { Window } from "./filters.ts";
import { failureSummary } from "./metrics.ts";

const statuses = { success: "成功", failure: "失败", cancelled: "取消" } as const;
const unknownSummary = "当前窗口的错误率和异常分类未知。";

interface Log {
  readonly requestId: string;
  readonly traceId: string | null;
  readonly service: keyof typeof services;
  readonly environment: string;
  readonly status: keyof typeof statuses;
  readonly startedAt: string;
  readonly latencyMs: number | null;
  readonly modelVersionId: string | null;
  readonly errorCode: string | null;
}

interface Filters extends Window {
  readonly requestId?: string;
  readonly service?: string;
  readonly status?: string;
}

function log(value: unknown): value is Log {
  return (
    isObject(value) &&
    isUuid(value.requestId) &&
    (value.traceId === null || isUuid(value.traceId)) &&
    typeof value.service === "string" &&
    Object.hasOwn(services, value.service) &&
    typeof value.status === "string" &&
    Object.hasOwn(statuses, value.status) &&
    typeof value.environment === "string" &&
    isTimestamp(value.startedAt) &&
    (value.latencyMs === null || typeof value.latencyMs === "number") &&
    (value.modelVersionId === null || isUuid(value.modelVersionId)) &&
    (value.errorCode === null || typeof value.errorCode === "string")
  );
}

function details(value: Log): HTMLElement {
  const item = element("details", "", "ops-fact");
  item.append(
    element(
      "summary",
      `${date(value.startedAt)} · ${services[value.service]} · ${statuses[value.status]}`,
    ),
    element("p", `请求标识 ${value.requestId}`),
    element(
      "p",
      `环境 ${value.environment} · 耗时 ${value.latencyMs === null ? "未知" : `${value.latencyMs} 毫秒`}`,
    ),
  );
  if (value.traceId) item.append(element("p", `链路标识 ${value.traceId}`));
  if (value.modelVersionId) item.append(element("p", `模型版本 ${value.modelVersionId}`));
  if (value.errorCode) item.append(element("p", `错误码 ${value.errorCode}`));
  return item;
}

async function download(context: Context, id: string): Promise<void> {
  const headers = new Headers({ Accept: "application/json", "X-Organization-ID": context.orgId });
  const signal = AbortSignal.any([context.signal, AbortSignal.timeout(15_000)]);
  const response = await fetch(`/api/v1/exports/${id}/download`, {
    headers,
    signal,
    cache: "no-store",
    mode: "same-origin",
    credentials: "same-origin",
    redirect: "error",
  });
  if (
    response.status !== 200 ||
    !response.headers.get("Content-Type")?.startsWith("application/json")
  ) {
    void response.body?.cancel().catch(() => {});
    throw new OpsError(
      response.status === 410 ? "日志文件已到期，请重新生成。" : "暂时无法下载该日志文件。",
      response.status,
    );
  }
  const blob = await response.blob();
  signal.throwIfAborted();
  const url = URL.createObjectURL(blob);
  const anchor = element("a");
  anchor.href = url;
  anchor.download = "声伴运行日志.json";
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function page(context: Context): void {
  const write = writer(context);
  const filters = card("日志范围");
  const time = windowFields();
  const service = servicePicker();
  const requestId = element("input");
  requestId.placeholder = "完整请求标识";
  const state = element("select");
  state.append(
    new Option("全部状态", ""),
    ...Object.entries(statuses).map(([key, text]) => new Option(text, key)),
  );
  const notice = live("设置环境和时段后查询。");
  const results = card("脱敏请求日志");
  const summary = live();
  const categories = element("ul", "", "ops-note");
  categories.hidden = true;
  const rows = element("div", "", "ops-stack");
  let selected: Filters | null = null;
  let cursor: string | null = null;
  let generation = 0;
  let busy = false;
  const next = button("加载更多", () => void load(true));
  next.hidden = true;
  const exportPanel = card("导出当前筛选结果");
  exportPanel.hidden = true;
  const purpose = element("input");
  purpose.maxLength = 200;
  purpose.required = true;
  const receipt = live();
  const file = element("div", "", "ops-actions");
  const go = button("生成脱敏文件", () => void createExport(), true);
  exportPanel.append(row(labelled("用途（必填）", purpose), go), receipt, file);
  results.append(summary, categories, rows, next);
  filters.append(
    time.element,
    row(
      labelled("请求标识（可选）", requestId),
      labelled("服务", service),
      labelled("状态", state),
      button("查询日志", () => void load(), true),
    ),
    notice,
  );
  if (context.actions.includes("ops.monitoring.read"))
    filters.append(link("查看服务指标与告警", pathFor("monitoring", context.orgId)));
  context.root.append(filters, results, exportPanel);
  mountDeadLetters(context);

  async function load(append = false): Promise<void> {
    const serial = ++generation;
    if (!append) {
      selected = null;
      cursor = null;
      rows.replaceChildren();
      summary.textContent = "";
      categories.replaceChildren();
      categories.hidden = true;
      file.replaceChildren();
      receipt.textContent = "";
      exportPanel.hidden = true;
      next.hidden = true;
    }
    try {
      const id = requestId.value.trim();
      if (!append && id && !isUuid(id)) throw new OpsError("请输入有效的请求标识。");
      const scope = append
        ? selected
        : {
            ...time.read(),
            ...(id ? { requestId: id } : {}),
            ...(service.value ? { service: service.value } : {}),
            ...(state.value ? { status: state.value } : {}),
          };
      if (!scope) return;
      const query = new URLSearchParams({
        environment: scope.environment,
        start: scope.start,
        end: scope.end,
      });
      if (scope.requestId) query.set("requestId", scope.requestId);
      if (scope.service) query.set("service", scope.service);
      if (scope.status) query.set("status", scope.status);
      if (append && cursor) query.set("cursor", cursor);
      notice.textContent = "正在查询已脱敏的日志…";
      next.disabled = true;
      const response = await request(context, `/ops/logs?${query}`);
      if (context.signal.aborted || serial !== generation) return;
      if (!isObject(response.data) || response.data.status !== "available") {
        notice.textContent = "该日志来源暂未接入或当前无法核验。";
        return;
      }
      const values = response.data.logs;
      if (!Array.isArray(values) || !values.every(log)) throw new OpsError("日志资料无法核对。");
      selected = scope;
      cursor = response.cursor;
      notice.textContent = `${scope.environment} · ${date(scope.start)} 至 ${date(scope.end)}`;
      rows.append(...values.map(details));
      if (!append && !values.length) rows.append(live("当前筛选暂无匹配日志。"));
      next.hidden = cursor === null;
      exportPanel.hidden = !context.actions.includes("ops.logs.export");
      if (!append && !scope.requestId && context.actions.includes("ops.monitoring.read")) {
        const metrics = new URLSearchParams({
          environment: scope.environment,
          start: scope.start,
          end: scope.end,
          granularity: "day",
        });
        if (scope.service) metrics.set("service", scope.service);
        summary.textContent = "正在读取该范围的异常汇总…";
        void request(context, `/ops/metrics?${metrics}`)
          .then(({ data }) => {
            if (selected !== scope || context.signal.aborted) return;
            const result = failureSummary(data, scope.start, scope.end);
            summary.textContent = result?.text ?? unknownSummary;
            const items = result?.categories ?? [];
            categories.replaceChildren(...items.map((item) => element("li", item)));
            categories.hidden = items.length === 0;
          })
          .catch(() => {
            if (selected === scope && !context.signal.aborted) summary.textContent = unknownSummary;
          });
      }
    } catch (error) {
      if (serial === generation && !context.recover(error)) notice.textContent = message(error);
    } finally {
      if (serial === generation) next.disabled = false;
    }
  }

  async function createExport(): Promise<void> {
    if (!selected || busy) return;
    const intent = purpose.value.trim();
    if (!intent) {
      receipt.textContent = "请填写日志导出用途。";
      purpose.focus();
      return;
    }
    const scope = selected;
    busy = true;
    go.disabled = true;
    receipt.textContent = "正在核对导出范围与授权…";
    try {
      const output = await write("/exports", {
        resourceType: "ops_logs",
        filters: scope,
        purpose: intent,
        format: "json",
      });
      if (selected !== scope || context.signal.aborted) return;
      if (
        !isObject(output) ||
        !isUuid(output.exportId) ||
        !isTimestamp(output.expiresAt) ||
        typeof output.rowCount !== "number"
      )
        throw new OpsError("导出回执暂时无法核对。");
      if (output.status !== "completed") throw new OpsError("该次导出已过期，请重新生成。", 410);
      const id = output.exportId;
      receipt.textContent = `已生成 ${output.rowCount} 条脱敏日志，有效至 ${date(output.expiresAt)}。`;
      file.replaceChildren(
        button("下载文件", () => {
          void download(context, id).catch((error: unknown) => {
            if (!context.recover(error)) receipt.textContent = message(error);
          });
        }),
      );
    } catch (error) {
      if (selected === scope && !context.recover(error)) receipt.textContent = message(error);
    } finally {
      busy = false;
      go.disabled = false;
    }
  }
}

mount("logs", "ops.logs.read", page);
