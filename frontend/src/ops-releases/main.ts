import {
  isObject,
  isPositiveInteger,
  isTimestamp,
  isUuid,
  sameId,
  sameInstant,
} from "../grants/api/primitives.ts";
import {
  button,
  card,
  date,
  element,
  labelled,
  live,
  message,
  mount,
  OpsError,
  request,
  row,
  writer,
} from "../ops-models/workspace.ts";
import type { Context } from "../ops-models/workspace.ts";
import {
  checkedOperation,
  operationFacts,
  operationStatus,
  readOperation,
  type DeploymentOperation,
} from "./operations.ts";

const states = {
  pending_review: "待独立审核",
  approved: "已批准",
  rejected: "已驳回",
  deploying: "灰度操作处理中",
  promoting: "放量操作处理中",
  canary: "灰度中",
  full: "全量",
  rolling_back: "回滚处理中",
  rolled_back: "基线已恢复",
  rollback_failed: "回滚失败",
  deployment_failed: "放量失败",
} as const;
const gates = {
  quality: "质量",
  safety: "安全",
  consent: "用途授权",
  rollback: "回滚基线",
} as const;

interface Gate {
  readonly evidenceId: string;
  readonly kind: keyof typeof gates;
  readonly result: "passed" | "failed" | "unknown";
  readonly expiresAt: string;
}

interface Release {
  readonly releaseId: string;
  readonly orgId: string;
  readonly submitterId: string;
  readonly reviewerId: string | null;
  readonly reviewedAt: string | null;
  readonly reviewReason: string | null;
  readonly revision: number;
  readonly updatedAt: string;
  readonly state: keyof typeof states;
  readonly ratio: number;
  readonly trafficKnown: boolean;
  readonly deploymentOperationId: string | null;
  readonly promotionIssue?: "RELEASE_SOURCES_BLOCKED";
  readonly evidence: {
    readonly modelVersionId: string;
    readonly artifactHash: string;
    readonly datasetVersionIds: readonly string[];
    readonly evaluationReportId: string;
    readonly consentSnapshotId: string;
    readonly evidenceSnapshotId: string;
    readonly baselineDeploymentId: string;
    readonly environment: string;
    readonly gates: readonly Gate[];
    readonly policy: {
      readonly ratioSteps: readonly number[];
      readonly minObservationSeconds: number;
      readonly validUntil: string;
    };
  };
}

type DetailTarget =
  | { readonly releaseId: string; readonly environment: string }
  | { readonly operationId: string; readonly environment: string };

function isEnvironment(value: unknown): value is string {
  return typeof value === "string" && /^[a-z][a-z0-9_-]{0,39}$/.test(value);
}

function operationFromLink(): DetailTarget | null {
  const query = new URLSearchParams(location.search);
  const ids = query.getAll("operationId");
  if (!ids.length) return null;
  const environments = query.getAll("environment");
  const [operationId] = ids;
  const [environment] = environments;
  if (
    ids.length !== 1 ||
    !isUuid(operationId) ||
    environments.length !== 1 ||
    !isEnvironment(environment)
  )
    throw new OpsError("告警关联的发布操作或环境无效。");
  return { operationId, environment };
}

function isGate(value: unknown): value is Gate {
  return (
    isObject(value) &&
    isUuid(value.evidenceId) &&
    typeof value.kind === "string" &&
    Object.hasOwn(gates, value.kind) &&
    ["passed", "failed", "unknown"].includes(String(value.result)) &&
    typeof value.expiresAt === "string"
  );
}

function release(value: unknown): value is Release {
  if (!isObject(value) || !isObject(value.evidence) || !isObject(value.evidence.policy))
    return false;
  const evidence = value.evidence;
  const policy = value.evidence.policy;
  return (
    isUuid(value.releaseId) &&
    isUuid(value.orgId) &&
    isUuid(value.submitterId) &&
    (value.reviewerId === null || isUuid(value.reviewerId)) &&
    (value.reviewedAt === null || typeof value.reviewedAt === "string") &&
    (value.reviewReason === null || typeof value.reviewReason === "string") &&
    typeof value.state === "string" &&
    Object.hasOwn(states, value.state) &&
    typeof value.ratio === "number" &&
    Number.isSafeInteger(value.ratio) &&
    value.ratio >= 0 &&
    value.ratio <= 100 &&
    isPositiveInteger(value.revision) &&
    isTimestamp(value.updatedAt) &&
    typeof value.trafficKnown === "boolean" &&
    (value.deploymentOperationId === null || isUuid(value.deploymentOperationId)) &&
    (value.promotionIssue === undefined || value.promotionIssue === "RELEASE_SOURCES_BLOCKED") &&
    isUuid(evidence.modelVersionId) &&
    isUuid(evidence.evidenceSnapshotId) &&
    isUuid(evidence.evaluationReportId) &&
    isUuid(evidence.consentSnapshotId) &&
    isUuid(evidence.baselineDeploymentId) &&
    typeof evidence.artifactHash === "string" &&
    isEnvironment(evidence.environment) &&
    Array.isArray(evidence.datasetVersionIds) &&
    evidence.datasetVersionIds.every(isUuid) &&
    Array.isArray(evidence.gates) &&
    evidence.gates.every(isGate) &&
    Array.isArray(policy.ratioSteps) &&
    policy.ratioSteps.every((step: unknown) => typeof step === "number") &&
    typeof policy.minObservationSeconds === "number" &&
    typeof policy.validUntil === "string"
  );
}

function stateChangeEventId(value: unknown, current: Release): string | null {
  if (
    isObject(value) &&
    value.type === "release.state_changed" &&
    isUuid(value.eventId) &&
    isUuid(value.resourceId) &&
    sameId(value.resourceId, current.releaseId) &&
    value.resourceVersion === current.revision &&
    isTimestamp(value.occurredAt) &&
    sameInstant(value.occurredAt, current.updatedAt)
  )
    return value.eventId;
  return null;
}

function input(placeholder = ""): HTMLInputElement {
  const field = element("input");
  field.placeholder = placeholder;
  field.required = true;
  return field;
}

function trafficDescription(value: Release): string {
  return value.trafficKnown
    ? `已确认流量 ${value.ratio}%`
    : `当前流量未知 · 最近一次确认 ${value.ratio}%`;
}

function page(context: Context): void {
  const write = writer(context);
  const notice = live();
  const list = element("div", "", "ops-stack");
  const detail = element("div", "", "ops-stack");
  const controls = card("发布申请");
  const state = element("select");
  state.append(
    new Option("全部状态", ""),
    ...Object.entries(states).map(([id, name]) => new Option(name, id)),
  );
  let current: DetailTarget | null = null;
  let cursor: string | null = null;
  let generation = 0;
  let detailGeneration = 0;
  let busy = false;
  const more = button("加载更多", () => void loadList(true));
  more.hidden = true;
  controls.append(
    row(
      labelled("状态", state),
      button("刷新清单", () => {
        if (current) void loadDetail(current);
        void loadList();
      }),
    ),
    notice,
  );
  context.root.append(controls, detail, list, more);

  function formAction(
    label: string,
    fn: () => Promise<void>,
    active = () => !context.signal.aborted,
  ): HTMLButtonElement {
    return button(
      label,
      () => {
        if (busy || !active()) return;
        busy = true;
        notice.textContent = "正在提交操作…";
        void fn()
          .catch((error: unknown) => {
            if (active() && !context.recover(error)) notice.textContent = message(error);
          })
          .finally(() => {
            busy = false;
          });
      },
      true,
    );
  }

  function createForm(): HTMLElement {
    const panel = card("新建发布申请");
    const model = input("模型版本标识");
    const chosen = new URLSearchParams(location.search).get("modelVersionId");
    if (isUuid(chosen)) model.value = chosen;
    const baseline = input("有效基线部署标识");
    const evidence = input("已核对证据快照标识");
    const environment = input("已授权环境");
    const submit = formAction("提交独立审核", async () => {
      if (
        ![model.value, baseline.value, evidence.value].every((id) => isUuid(id.trim())) ||
        !isEnvironment(environment.value.trim())
      ) {
        throw new OpsError("请填写有效的版本、基线、证据标识及环境。");
      }
      const value = await write("/ops/releases", {
        modelVersionId: model.value.trim(),
        baselineDeploymentId: baseline.value.trim(),
        evidenceSnapshotId: evidence.value.trim(),
        environment: environment.value.trim(),
      });
      if (!release(value) || !sameId(value.orgId, context.orgId))
        throw new OpsError("提交回执暂时无法核对。");
      notice.textContent = "已收到发布申请回执。";
      await loadDetail({ releaseId: value.releaseId, environment: value.evidence.environment });
      void loadList();
    });
    const grid = element("div", "", "ops-grid");
    grid.append(
      labelled("模型版本", model),
      labelled("回滚基线", baseline),
      labelled("证据快照", evidence),
      labelled("目标环境", environment),
    );
    panel.append(grid, row(submit));
    return panel;
  }

  function drawDetail(
    value: Release,
    eventId: string | null,
    target: DetailTarget,
    linked: DeploymentOperation | null,
  ): void {
    const version = detailGeneration;
    const currentDetail = () =>
      version === detailGeneration && current === target && !context.signal.aborted;
    const record = card(states[value.state]);
    const source = value.evidence;
    const base = `/ops/releases/${value.releaseId}`;
    const actor = context.identity.data.userId;
    const releaseTarget = { releaseId: value.releaseId, environment: source.environment };
    const historical =
      linked !== null && !sameId(linked.deploymentOperationId, value.deploymentOperationId ?? "");
    record.append(
      element("p", trafficDescription(value), value.trafficKnown ? "ops-metric" : "ops-note"),
      element(
        "p",
        `环境 ${source.environment} · 修订 ${value.revision} · 申请 ${value.releaseId}`,
        "ops-note",
      ),
      element(
        "p",
        eventId ? `状态变更事件 ${eventId}` : "此修订的状态变更事件暂无法核对。",
        "ops-note",
      ),
      element(
        "p",
        value.reviewerId
          ? `审核人 ${value.reviewerId}${value.reviewedAt ? ` · ${date(value.reviewedAt)}` : ""}`
          : `提交人 ${value.submitterId}`,
        "ops-note",
      ),
    );
    if (value.reviewReason) record.append(element("p", value.reviewReason));
    if (value.promotionIssue)
      record.append(element("p", "发布来源的授权已受限，当前不可放量。", "ops-note"));
    const facts = element("details");
    facts.append(
      element("summary", "查看绑定证据"),
      element("p", `产物 SHA-256 ${source.artifactHash}`),
      element("p", `数据集 ${source.datasetVersionIds.join("、")}`),
      element("p", `评测报告 ${source.evaluationReportId}`),
      element("p", `用途快照 ${source.consentSnapshotId}`),
      element("p", `证据快照 ${source.evidenceSnapshotId}`),
      element("p", `回滚基线 ${source.baselineDeploymentId}`),
      element(
        "p",
        `允许流量步骤 ${source.policy.ratioSteps.join("%、")}% · 最少观察 ${source.policy.minObservationSeconds} 秒`,
      ),
      element("p", `政策有效至 ${date(source.policy.validUntil)}`),
    );
    for (const gate of source.gates) {
      const outcome =
        gate.result === "passed" ? "已通过" : gate.result === "failed" ? "未通过" : "未核验";
      facts.append(
        element(
          "p",
          `${gates[gate.kind]} · ${outcome} · ${gate.evidenceId} · ${date(gate.expiresAt)}`,
        ),
      );
    }
    record.append(facts);
    const approvedActor =
      !sameId(actor, value.submitterId) && !sameId(actor, value.reviewerId ?? "");
    if (
      !historical &&
      value.state === "pending_review" &&
      approvedActor &&
      context.actions.includes("ops.releases.review")
    ) {
      const reason = element("textarea");
      reason.rows = 3;
      reason.maxLength = 1000;
      const review = (decision: "approve" | "reject") => async () => {
        const comment = reason.value.trim();
        if (decision === "reject" && !comment) throw new OpsError("驳回须填写理由。");
        const result = await write(`${base}/review`, {
          decision,
          reason: comment || null,
          gateEvidenceIds:
            decision === "approve" ? source.gates.map((item) => item.evidenceId) : [],
          expectedRevision: value.revision,
        });
        if (!currentDetail()) return;
        if (
          !release(result) ||
          !sameId(result.orgId, context.orgId) ||
          !sameId(result.releaseId, value.releaseId) ||
          result.evidence.environment !== source.environment
        )
          throw new OpsError("审核回执暂时无法核对。");
        notice.textContent = "已收到审核回执。";
        await loadDetail(releaseTarget);
        void loadList();
      };
      const approve = formAction("批准发布申请", review("approve"), currentDetail);
      approve.disabled = value.promotionIssue !== undefined;
      record.append(
        labelled("审核意见（驳回时必填）", reason),
        row(approve, formAction("驳回发布申请", review("reject"), currentDetail)),
      );
    }
    const execute =
      !historical && approvedActor && context.actions.includes("ops.releases.execute");
    if (execute) {
      if (
        !value.promotionIssue &&
        value.trafficKnown &&
        ["approved", "canary", "deployment_failed"].includes(value.state)
      ) {
        const step = source.policy.ratioSteps.find((target) => target > value.ratio);
        if (step !== undefined) {
          const health = input("当前流量的健康证据标识");
          record.append(
            row(
              labelled("健康证据", health),
              formAction(
                `申请放量至 ${step}%`,
                async () => {
                  if (!isUuid(health.value.trim()))
                    throw new OpsError("请提供当前流量的有效健康证据标识。");
                  const result = await write(`${base}/promote`, {
                    targetRatio: step,
                    healthEvidenceId: health.value.trim(),
                    expectedRevision: value.revision,
                  });
                  if (!currentDetail()) return;
                  const operation = checkedOperation(result, {
                    releaseId: value.releaseId,
                    action: "promote",
                    targetRatio: step,
                  });
                  notice.textContent = operationStatus(operation);
                  await loadDetail(releaseTarget);
                  void loadList();
                },
                currentDetail,
              ),
            ),
          );
        }
      }
      if (
        ["canary", "full", "rollback_failed", "deployment_failed"].includes(value.state) &&
        (value.ratio > 0 || !value.trafficKnown)
      ) {
        const reason = input("回滚理由");
        record.append(
          row(
            labelled("回滚理由", reason),
            formAction(
              "申请恢复基线",
              async () => {
                if (!reason.value.trim()) throw new OpsError("请填写回滚理由。");
                const result = await write(`${base}/rollback`, {
                  baselineDeploymentId: source.baselineDeploymentId,
                  reason: reason.value.trim(),
                  expectedRevision: value.revision,
                });
                if (!currentDetail()) return;
                const operation = checkedOperation(result, {
                  releaseId: value.releaseId,
                  action: "rollback",
                  targetRatio: 0,
                });
                notice.textContent = operationStatus(operation);
                await loadDetail(releaseTarget);
                void loadList();
              },
              currentDetail,
            ),
          ),
        );
      }
    }
    const operationId = linked?.deploymentOperationId ?? value.deploymentOperationId;
    if (operationId) {
      const receipt = element("section", "", "ops-fact");
      receipt.append(live("正在读取已登记的执行状态…"));
      record.append(receipt);
      const showReceipt = (operation: DeploymentOperation) => {
        if (!currentDetail()) return;
        receipt.replaceChildren(
          element("h3", historical ? "历史发布操作" : "当前发布操作"),
          ...operationFacts(operation),
        );
        if (historical) {
          receipt.append(
            button("查看申请当前状态", () => {
              if (!busy && currentDetail()) void loadDetail(releaseTarget);
            }),
          );
        } else if (
          execute &&
          !value.trafficKnown &&
          sameId(operation.deploymentOperationId, value.deploymentOperationId ?? "") &&
          operation.status !== "applied"
        ) {
          receipt.append(
            formAction(
              "向执行方查询回执",
              async () => {
                const result = await write(
                  `/ops/deployment-operations/${operationId}/reconcile`,
                  {},
                );
                if (!currentDetail()) return;
                const updated = checkedOperation(result, {
                  operationId,
                  releaseId: value.releaseId,
                  action: operation.action,
                  targetRatio: operation.targetRatio,
                });
                notice.textContent = operationStatus(updated);
                await loadDetail(target);
                void loadList();
              },
              currentDetail,
            ),
          );
        }
      };
      if (linked) showReceipt(linked);
      else
        void readOperation(context, operationId, value.releaseId)
          .then(showReceipt)
          .catch((error: unknown) => {
            if (currentDetail() && !context.recover(error)) receipt.textContent = message(error);
          });
    }
    detail.replaceChildren(record);
  }

  async function loadDetail(target: DetailTarget): Promise<void> {
    const version = ++detailGeneration;
    current = target;
    const currentDetail = () => version === detailGeneration && !context.signal.aborted;
    detail.replaceChildren(live("正在读取发布申请…"));
    try {
      let linked: DeploymentOperation | null = null;
      let id: string;
      if ("operationId" in target) {
        linked = await readOperation(context, target.operationId);
        if (!currentDetail()) return;
        id = linked.releaseId;
      } else id = target.releaseId;
      const { data } = await request(context, `/ops/releases/${id}`);
      if (!currentDetail()) return;
      if (
        !isObject(data) ||
        !release(data) ||
        !sameId(data.releaseId, id) ||
        !sameId(data.orgId, context.orgId) ||
        data.evidence.environment !== target.environment
      )
        throw new OpsError("申请与当前选择不一致。");
      drawDetail(data, stateChangeEventId(data.stateChangeEvent, data), target, linked);
    } catch (error) {
      if (currentDetail() && !context.recover(error)) detail.replaceChildren(live(message(error)));
    }
  }

  async function loadList(append = false): Promise<void> {
    const currentGeneration = ++generation;
    const query = new URLSearchParams();
    if (state.value) query.set("status", state.value);
    if (append && cursor) query.set("cursor", cursor);
    if (!append) list.replaceChildren(live("正在读取发布清单…"));
    try {
      const result = await request(context, `/ops/releases?${query}`);
      if (!Array.isArray(result.data) || !result.data.every(release))
        throw new OpsError("发布清单暂时无法核对。");
      if (currentGeneration !== generation || context.signal.aborted) return;
      if (result.data.some((value) => !sameId(value.orgId, context.orgId)))
        throw new OpsError("发布清单与当前机构不一致。");
      const items = result.data.map((value) => {
        const entry = card(states[value.state]);
        entry.append(
          element("p", `申请编号 ${value.releaseId}`, "ops-note"),
          element("p", `提交人 ${value.submitterId}`, "ops-note"),
          element(
            "p",
            `${value.evidence.environment} · 模型 ${value.evidence.modelVersionId}`,
            "ops-note",
          ),
          element("p", trafficDescription(value), "ops-note"),
          row(
            button("查看申请", () => {
              if (!busy)
                void loadDetail({
                  releaseId: value.releaseId,
                  environment: value.evidence.environment,
                });
            }),
          ),
        );
        return entry;
      });
      if (append) list.append(...items);
      else list.replaceChildren(...(items.length ? items : [live("当前范围暂无发布申请。")]));
      cursor = result.cursor;
      more.hidden = cursor === null;
    } catch (error) {
      if (currentGeneration === generation && !context.recover(error)) {
        if (append) notice.textContent = message(error);
        else list.replaceChildren(live(message(error)));
      }
    }
  }
  if (context.actions.includes("ops.releases.submit")) controls.after(createForm());
  state.addEventListener("change", () => void loadList());
  try {
    const linked = operationFromLink();
    if (linked) void loadDetail(linked);
  } catch (error) {
    detail.replaceChildren(live(message(error)));
  }
  void loadList();
}

mount("releases", "ops.releases.read", page);
