import {
  isObject,
  isPositiveInteger,
  isTimestamp,
  isUuid,
  sameId,
} from "../grants/api/primitives.ts";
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
import { exactWindow, monitoringWindow, servicePicker } from "./filters.ts";
import { metricSections } from "./metrics.ts";

const states = {
  pending: "等待触发",
  firing: "告警中",
  acknowledged: "已接单",
  resolved: "监控确认恢复",
} as const;
const severities = { info: "提示", warning: "警告", critical: "严重" } as const;

interface Alert {
  readonly revision: number;
  readonly state: keyof typeof states;
  readonly ownerId: string | null;
  readonly acknowledgedAt: string | null;
  readonly observation: {
    readonly alertId: string;
    readonly ruleVersionId: string;
    readonly environment: string;
    readonly operationId?: string | null;
    readonly severity: keyof typeof severities;
    readonly service: string;
    readonly startedAt: string;
    readonly observedAt: string;
    readonly resolvedAt: string | null;
  };
}

function alert(value: unknown): value is Alert {
  if (!isObject(value) || !isObject(value.observation)) return false;
  const source = value.observation;
  return (
    isUuid(source.alertId) &&
    isUuid(source.ruleVersionId) &&
    typeof source.environment === "string" &&
    /^[a-z][a-z0-9_-]{0,39}$/.test(source.environment) &&
    (source.operationId === undefined ||
      source.operationId === null ||
      isUuid(source.operationId)) &&
    typeof source.severity === "string" &&
    Object.hasOwn(severities, source.severity) &&
    typeof source.service === "string" &&
    isTimestamp(source.startedAt) &&
    isTimestamp(source.observedAt) &&
    (source.resolvedAt === null || isTimestamp(source.resolvedAt)) &&
    typeof value.state === "string" &&
    Object.hasOwn(states, value.state) &&
    isPositiveInteger(value.revision) &&
    (value.ownerId === null || isUuid(value.ownerId)) &&
    (value.acknowledgedAt === null || isTimestamp(value.acknowledgedAt))
  );
}

function page(context: Context): void {
  const write = writer(context);
  const now = Date.parse(context.identity.meta.serverTime);
  const canReadReleases = context.identity.data.memberships.some(
    (member) =>
      member.status === "active" &&
      Date.parse(member.expiresAt) > now &&
      sameId(member.orgId, context.orgId) &&
      ["algorithm", "reviewer", "release_executor"].includes(member.role) &&
      member.actions.includes("ops.releases.read") &&
      member.resources.some((resource) => sameId(resource, context.orgId)),
  );
  const filter = card("服务与识别指标");
  const time = monitoringWindow(context.signal, () => void load(false));
  const service = servicePicker();
  const model = element("input");
  model.placeholder = "模型版本标识";
  const granularity = element("select");
  granularity.append(
    new Option("按天", "day"),
    new Option("按小时", "hour"),
    new Option("按周", "week"),
  );
  const status = live("选择范围后读取指标和告警。");
  const queryScope = element("p", "", "ops-note");
  const figures = element("div", "", "ops-grid");
  const alertPanel = card("告警");
  const filterState = element("select");
  filterState.append(
    new Option("全部状态", ""),
    ...Object.entries(states).map(([key, label]) => new Option(label, key)),
  );
  const alertNotice = live();
  const alertRows = element("div", "", "ops-stack");
  const actions = row(
    labelled("告警状态", filterState),
    ...(canReadReleases ? [link("受控发布与回滚", pathFor("releases", context.orgId))] : []),
  );
  let activeEnvironment: string | null = null;
  let environmentGeneration = 0;
  let cursor: string | null = null;
  let selected = 0;
  let alertRequest = 0;
  let busy = false;
  const more = button("加载更多告警", () => void loadAlerts(true));
  more.hidden = true;
  alertPanel.append(actions, alertNotice, alertRows, more);
  filter.append(
    time.element,
    row(
      labelled("服务", service),
      labelled("模型版本（可选）", model),
      labelled("统计粒度", granularity),
      button("读取指标和告警", () => void load(), true),
    ),
    queryScope,
    status,
  );
  context.root.append(filter, figures, alertPanel);

  async function load(refreshAlerts = true): Promise<void> {
    const serial = ++selected;
    try {
      const range = time.read();
      const selectedModel = model.value.trim();
      if (selectedModel && !isUuid(selectedModel)) throw new OpsError("模型版本标识无效。");
      const query = new URLSearchParams({ ...range, granularity: granularity.value });
      if (selectedModel) query.set("modelVersionId", selectedModel);
      if (service.value) query.set("service", service.value);
      const selection = [
        exactWindow(range),
        `环境 ${range.environment}`,
        service.selectedOptions[0]?.text ?? "全部服务",
        granularity.selectedOptions[0]?.text ?? "按天",
        selectedModel ? `筛选模型版本 ${selectedModel}` : "未限定模型版本",
      ].join(" · ");
      figures.replaceChildren();
      queryScope.textContent = `查询范围 ${selection}`;
      const reloadAlerts = refreshAlerts || activeEnvironment !== range.environment;
      if (activeEnvironment !== range.environment) environmentGeneration += 1;
      activeEnvironment = range.environment;
      status.textContent = "正在读取该范围的监控指标…";
      if (reloadAlerts) void loadAlerts();
      const { data } = await request(context, `/ops/metrics?${query}`);
      if (serial !== selected || context.signal.aborted) return;
      if (isObject(data) && data.status === "unavailable") {
        status.textContent = "所选范围的监控来源暂未接入或当前无法核验。";
        return;
      }
      if (
        !isObject(data) ||
        data.status !== "available" ||
        !Array.isArray(data.metrics) ||
        !Array.isArray(data.resourceUsage)
      )
        throw new OpsError("指标回执无法核对。");
      status.textContent = "";
      figures.replaceChildren(...metricSections(data, { modelVersionId: selectedModel || null }));
    } catch (error) {
      if (serial === selected && !context.recover(error)) status.textContent = message(error);
    }
  }

  function renderAlert(value: Alert, environment: string): HTMLElement {
    const item = element("article", "", "ops-fact");
    const source = value.observation;
    item.append(
      element("strong", `${severities[source.severity]} · ${states[value.state]}`),
      element("p", `${source.service} · ${source.alertId}`, "ops-note"),
      element(
        "p",
        `触发 ${date(source.startedAt)} · 最近观测 ${date(source.observedAt)}`,
        "ops-note",
      ),
      element("p", `规则版本 ${source.ruleVersionId}`, "ops-note"),
    );
    if (source.operationId) {
      item.append(element("p", `发布操作 ${source.operationId}`, "ops-note"));
      if (canReadReleases) {
        const query = new URLSearchParams({
          operationId: source.operationId,
          environment: source.environment,
        });
        item.append(link("查看发布操作回执", pathFor("releases", context.orgId, query)));
      }
    }
    if (value.ownerId) item.append(element("p", `负责人 ${value.ownerId}`, "ops-note"));
    if (value.acknowledgedAt)
      item.append(element("p", `接单时间 ${date(value.acknowledgedAt)}`, "ops-note"));
    if (source.resolvedAt)
      item.append(element("p", `恢复时间 ${date(source.resolvedAt)}`, "ops-note"));
    if (
      context.actions.includes("ops.alerts.manage") &&
      (value.state === "firing" || value.state === "acknowledged")
    ) {
      const claim = value.state === "firing";
      const generation = environmentGeneration;
      const current = () => !context.signal.aborted && generation === environmentGeneration;
      const owner = element("input");
      owner.placeholder = "同机构运营账号标识";
      const run = async () => {
        if (busy || !current()) return;
        const ownerId = claim ? context.identity.data.userId : owner.value.trim();
        if (!isUuid(ownerId)) {
          alertNotice.textContent = "请输入有效的负责人账号标识。";
          return;
        }
        busy = true;
        try {
          const receipt = await write(
            `/ops/alerts?${new URLSearchParams({ environment })}`,
            {
              alertId: source.alertId,
              ownerId,
              action: claim ? "ack" : "transfer",
              expectedRevision: value.revision,
            },
            "PATCH",
          );
          if (!current()) return;
          if (
            !alert(receipt) ||
            receipt.observation.environment !== environment ||
            !sameId(receipt.observation.alertId, source.alertId) ||
            receipt.ownerId === null ||
            !sameId(receipt.ownerId, ownerId) ||
            receipt.revision <= value.revision
          )
            throw new OpsError("告警处理回执与原范围不符。");
          await loadAlerts();
          if (current())
            alertNotice.textContent = claim
              ? "接单已登记，恢复时间由持续监控确认。"
              : "已登记负责人变更。";
        } catch (error) {
          if (current() && !context.recover(error)) alertNotice.textContent = message(error);
        } finally {
          busy = false;
        }
      };
      const controls = row(button(claim ? "接单" : "转派", () => void run()));
      if (!claim) controls.prepend(labelled("新负责人", owner));
      item.append(controls);
    }
    return item;
  }

  async function loadAlerts(append = false): Promise<void> {
    const environment = activeEnvironment;
    if (!environment) return;
    const serial = ++alertRequest;
    const query = new URLSearchParams({ environment });
    if (filterState.value) query.set("status", filterState.value);
    if (append && cursor) query.set("cursor", cursor);
    if (!append) {
      cursor = null;
      alertRows.replaceChildren();
      more.hidden = true;
    }
    alertNotice.textContent = "正在读取告警…";
    more.disabled = true;
    try {
      const result = await request(context, `/ops/alerts?${query}`);
      const data = result.data;
      if (serial !== alertRequest || context.signal.aborted) return;
      if (
        !isObject(data) ||
        !Array.isArray(data.alerts) ||
        !data.alerts.every(alert) ||
        data.alerts.some((value) => value.observation.environment !== environment)
      )
        throw new OpsError("告警资料无法核对。");
      alertRows.append(...data.alerts.map((value) => renderAlert(value, environment)));
      cursor = result.cursor;
      more.hidden = !cursor;
      alertNotice.textContent =
        data.sourceStatus !== "available"
          ? "外部监控告警来源暂时无法核验。"
          : data.alerts.length
            ? ""
            : "当前范围暂无告警。";
    } catch (error) {
      if (serial === alertRequest && !context.recover(error))
        alertNotice.textContent = message(error);
    } finally {
      if (serial === alertRequest) more.disabled = false;
    }
  }
  filterState.addEventListener("change", () => void loadAlerts());
}

mount("monitoring", "ops.monitoring.read", page);
