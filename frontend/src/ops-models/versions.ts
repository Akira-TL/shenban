import { isObject, isUuid } from "../grants/api/primitives.ts";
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
  OpsError,
} from "./workspace.ts";
import type { Context } from "./workspace.ts";

const families = {
  general_asr: "共用识别模型",
  personal_asr: "个人适配模型",
  pronunciation: "发音分析",
  tts: "语音合成",
} as const;
const names = {
  cer: "字符错误率",
  exact_matches: "整句完全匹配",
  real_time_factor: "实时因子",
  wer: "词错误率",
  p95_ms: "第95百分位延迟",
  mean_absolute_error: "平均绝对误差",
  mean_opinion_score: "平均意见得分",
} as const;

interface Metric {
  readonly key: keyof typeof names;
  readonly value: number;
  readonly unit: "ratio" | "samples" | "milliseconds" | "points";
  readonly sampleCount: number;
  readonly numerator: number | null;
  readonly denominator: number | null;
}

interface Evaluation {
  readonly evaluationReportId: string;
  readonly datasetVersion: string;
  readonly population: string;
  readonly split: "validation" | "test";
  readonly normalizationVersion: string;
  readonly protocolVersion: string;
  readonly cohortRef: string;
  readonly sourceRef: string;
  readonly sampleCount: number;
  readonly speakerCount: number | null;
  readonly metrics: readonly Metric[];
}

interface Version {
  readonly modelId: string;
  readonly versionId: string;
  readonly family: keyof typeof families;
  readonly version: string;
  readonly scope: "research" | "governed";
  readonly artifactRef: string;
  readonly artifactHash: string | null;
  readonly artifactStatus: "present" | "verified" | "unverified";
  readonly datasetVersionIds: readonly string[];
  readonly evaluations: readonly Evaluation[];
}

interface Pair {
  readonly firstReportId: string;
  readonly secondReportId: string;
  readonly split: "validation" | "test";
}

interface Catalog {
  readonly versions: readonly Version[];
  readonly registryStatus: "available" | "unconfigured" | "unavailable";
  readonly researchStatus: "available" | "unavailable";
  readonly totalCount: number;
  readonly comparable: boolean | null;
  readonly comparableReason: string | null;
  readonly evaluationPairs: readonly Pair[];
}

function key<T extends object>(object: T, value: unknown): value is Extract<keyof T, string> {
  return typeof value === "string" && Object.hasOwn(object, value);
}

function count(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function metric(value: unknown): value is Metric {
  return (
    isObject(value) &&
    key(names, value.key) &&
    typeof value.value === "number" &&
    Number.isFinite(value.value) &&
    ["ratio", "samples", "milliseconds", "points"].includes(String(value.unit)) &&
    count(value.sampleCount) &&
    (value.numerator === null || count(value.numerator)) &&
    (value.denominator === null || count(value.denominator))
  );
}

function evaluation(value: unknown): value is Evaluation {
  return (
    isObject(value) &&
    isUuid(value.evaluationReportId) &&
    typeof value.datasetVersion === "string" &&
    typeof value.population === "string" &&
    (value.split === "validation" || value.split === "test") &&
    typeof value.normalizationVersion === "string" &&
    typeof value.protocolVersion === "string" &&
    typeof value.cohortRef === "string" &&
    typeof value.sourceRef === "string" &&
    count(value.sampleCount) &&
    (value.speakerCount === null || count(value.speakerCount)) &&
    Array.isArray(value.metrics) &&
    value.metrics.every(metric)
  );
}

function version(value: unknown): value is Version {
  return (
    isObject(value) &&
    isUuid(value.modelId) &&
    isUuid(value.versionId) &&
    key(families, value.family) &&
    typeof value.version === "string" &&
    (value.scope === "research" || value.scope === "governed") &&
    typeof value.artifactRef === "string" &&
    (value.artifactHash === null || typeof value.artifactHash === "string") &&
    ["present", "unverified", "verified"].includes(String(value.artifactStatus)) &&
    Array.isArray(value.datasetVersionIds) &&
    value.datasetVersionIds.every(isUuid) &&
    Array.isArray(value.evaluations) &&
    value.evaluations.every(evaluation)
  );
}

function pair(value: unknown): value is Pair {
  return (
    isObject(value) &&
    isUuid(value.firstReportId) &&
    isUuid(value.secondReportId) &&
    (value.split === "validation" || value.split === "test")
  );
}

function catalog(value: unknown): value is Catalog {
  return (
    isObject(value) &&
    Array.isArray(value.versions) &&
    value.versions.every(version) &&
    ["available", "unconfigured", "unavailable"].includes(String(value.registryStatus)) &&
    (value.researchStatus === "available" || value.researchStatus === "unavailable") &&
    count(value.totalCount) &&
    (value.comparable === null || typeof value.comparable === "boolean") &&
    (value.comparableReason === null || typeof value.comparableReason === "string") &&
    Array.isArray(value.evaluationPairs) &&
    value.evaluationPairs.every(pair)
  );
}

function format(metric: Metric): string {
  const percent = metric.key === "cer" || metric.key === "wer";
  return (
    (percent ? metric.value * 100 : metric.value).toLocaleString("zh-CN", {
      maximumFractionDigits: 4,
    }) +
    (percent
      ? "%"
      : metric.unit === "milliseconds"
        ? " 毫秒"
        : metric.unit === "samples"
          ? " 条"
          : "")
  );
}

function evaluationCard(item: Evaluation, label?: string): HTMLElement {
  const result = element("article", "", "ops-fact");
  const split = item.split === "validation" ? "验证集" : "独立测试集";
  result.append(
    element("h3", label ? `${label} · ${split}` : split),
    element(
      "p",
      `${item.population} · ${item.sampleCount} 条${item.speakerCount ? ` / ${item.speakerCount} 人` : ""}`,
    ),
    element("p", `${item.datasetVersion} · ${item.normalizationVersion}`, "ops-note"),
  );
  for (const metric of item.metrics) {
    const fractions =
      metric.numerator !== null && metric.denominator !== null
        ? `（${metric.numerator} / ${metric.denominator}）`
        : "";
    result.append(element("p", `${names[metric.key]} · ${format(metric)} ${fractions}`));
  }
  const provenance = element("details");
  provenance.append(
    element("summary", "评测来源"),
    element("p", item.sourceRef),
    element("p", item.protocolVersion),
  );
  result.append(provenance);
  return result;
}

async function list(context: Context, query: URLSearchParams) {
  const response = await request(context, `/ops/model-versions?${query}`);
  if (!catalog(response.data)) throw new OpsError("模型目录返回的数据无法核对。");
  return { value: response.data, cursor: response.cursor };
}

function page(context: Context): void {
  const filters = card("筛选与比较");
  const family = element("select");
  family.append(
    new Option("全部家族", ""),
    ...Object.entries(families).map(([id, text]) => new Option(text, id)),
  );
  const chosen = new Map<string, Version>();
  const selection = live();
  const feedback = live();
  const results = element("div", "", "ops-stack");
  const comparison = element("div", "", "ops-stack");
  const compare = button("比较所选版本", () => void compareSelected(), true);
  const more = button("加载更多", () => void load(true));
  const clear = button("清除选择", () => {
    chosen.clear();
    comparison.replaceChildren();
    render();
  });
  let versions: readonly Version[] = [];
  let cursor: string | null = null;
  let serial = 0;
  let comparing = false;
  compare.disabled = true;
  more.hidden = true;
  filters.append(labelled("模型家族", family), row(compare, clear), selection, feedback);
  context.root.append(filters, comparison, results, more);

  function render(): void {
    selection.textContent = chosen.size
      ? `已选择 ${[...chosen.values()].map((item) => item.version).join("、")}`
      : "选择两个版本进行比较。";
    compare.disabled = chosen.size !== 2 || comparing;
    results.replaceChildren(
      ...versions.map((item) => {
        const box = card(item.version);
        box.append(
          element(
            "p",
            `${families[item.family]} · ${item.scope === "research" ? "研究范围" : "治理候选"}`,
          ),
          element("p", item.artifactRef, "ops-note"),
        );
        if (item.scope === "research") {
          box.append(
            element("p", "成人普通话短句与指令研究。实时因子为离线批量评测口径。", "ops-note"),
          );
        }
        const check = element("input");
        check.type = "checkbox";
        check.checked = chosen.has(item.versionId);
        check.disabled = comparing || (chosen.size >= 2 && !check.checked);
        const label = element("label");
        label.append(check, document.createTextNode("选入对比"));
        check.addEventListener("change", () => {
          if (check.checked) chosen.set(item.versionId, item);
          else chosen.delete(item.versionId);
          comparison.replaceChildren();
          render();
          document.getElementById(`compare-${item.versionId}`)?.focus();
        });
        check.id = `compare-${item.versionId}`;
        const actions = row(label);
        if (item.scope === "governed" && context.actions.includes("ops.releases.submit")) {
          actions.append(
            link(
              "发起发布申请",
              pathFor(
                "releases",
                context.orgId,
                new URLSearchParams({ modelVersionId: item.versionId }),
              ),
            ),
          );
        }
        const details = element("details");
        const meta = element("div", "", "ops-stack");
        meta.append(
          element(
            "p",
            item.artifactHash ? `产物 SHA-256 ${item.artifactHash}` : "研究产物未登记发布摘要。",
          ),
          ...item.evaluations.map((record) => evaluationCard(record)),
        );
        details.append(element("summary", "查看版本证据"), meta);
        box.append(actions, details);
        return box;
      }),
    );
  }

  async function load(append = false): Promise<void> {
    const current = ++serial;
    const query = new URLSearchParams();
    if (family.value) query.set("family", family.value);
    if (append && cursor) query.set("cursor", cursor);
    if (!append) {
      versions = [];
      results.replaceChildren();
      more.hidden = true;
    }
    more.disabled = true;
    feedback.textContent = "正在读取模型版本…";
    try {
      const next = await list(context, query);
      if (context.signal.aborted || current !== serial) return;
      versions = append ? [...versions, ...next.value.versions] : next.value.versions;
      cursor = next.cursor;
      more.hidden = cursor === null;
      const registry =
        next.value.registryStatus === "available"
          ? ""
          : next.value.registryStatus === "unconfigured"
            ? "治理目录尚未接入。"
            : "治理目录暂时无法核验。";
      feedback.textContent = [versions.length ? "" : "当前筛选范围没有可读取的版本。", registry]
        .filter(Boolean)
        .join(" ");
      render();
    } catch (error) {
      if (current === serial && !context.recover(error)) feedback.textContent = message(error);
    } finally {
      if (current === serial) more.disabled = false;
    }
  }

  async function compareSelected(): Promise<void> {
    if (chosen.size !== 2 || comparing) return;
    const ids = [...chosen.keys()];
    const query = new URLSearchParams({ compareIds: ids.join(",") });
    comparing = true;
    clear.disabled = true;
    render();
    comparison.replaceChildren(live("正在核对评测口径…"));
    try {
      const { value } = await list(context, query);
      const [first, second] = value.versions;
      if (!first || !second || first.versionId !== ids[0] || second.versionId !== ids[1])
        throw new OpsError("对比结果与所选版本不一致。");
      const box = card("版本比较");
      box.append(
        element("p", `${first.version} 与 ${second.version}`),
        element("p", value.comparableReason ?? "暂无可用的口径结论。", "ops-note"),
      );
      for (const pair of value.evaluationPairs) {
        const left = first.evaluations.find(
          (item) => item.evaluationReportId === pair.firstReportId,
        );
        const right = second.evaluations.find(
          (item) => item.evaluationReportId === pair.secondReportId,
        );
        if (left && right) {
          const columns = element("div", "", "ops-grid");
          columns.append(
            evaluationCard(left, first.version),
            evaluationCard(right, second.version),
          );
          box.append(columns);
        }
      }
      if (!context.signal.aborted) comparison.replaceChildren(box);
    } catch (error) {
      if (!context.recover(error)) comparison.replaceChildren(live(message(error)));
    } finally {
      comparing = false;
      clear.disabled = false;
      if (!context.signal.aborted) render();
    }
  }

  family.addEventListener("change", () => void load());
  void load();
}

mount("models", "ops.models.read", page);
