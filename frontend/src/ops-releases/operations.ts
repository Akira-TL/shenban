import { isObject, isTimestamp, isUuid, sameId } from "../grants/api/primitives.ts";
import { date, element, OpsError, request, type Context } from "../ops-models/workspace.ts";

const operationStatuses = {
  pending_dispatch: "执行请求已登记，等待执行方确认",
  accepted: "执行方已接收，等待实际流量回执",
  applied: "已收到实际流量回执",
  failed: "执行方报告操作失败",
  unknown: "执行结果未知，请查询执行方回执",
} as const;

const observationResults = {
  accepted: "执行方已接收",
  applied: "执行方已应用",
  failed: "执行方报告失败",
  not_found: "执行方未查到该操作",
} as const;

type DeploymentAction = "promote" | "rollback";

interface Observation {
  readonly result: keyof typeof observationResults;
  readonly observedAt: string;
  readonly observedRatio: number | null;
  readonly deploymentId: string | null;
  readonly baselineRestored: boolean | null;
}

export interface DeploymentOperation {
  readonly deploymentOperationId: string;
  readonly releaseId: string;
  readonly action: DeploymentAction;
  readonly targetRatio: number;
  readonly status: keyof typeof operationStatuses;
  readonly observation?: Observation;
  readonly dispatchError?: "RELEASE_SOURCES_BLOCKED";
}

interface OperationBinding {
  readonly operationId?: string;
  readonly releaseId?: string;
  readonly action?: DeploymentAction;
  readonly targetRatio?: number;
}

function ratio(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 && value <= 100;
}

function isObservation(value: unknown): value is Observation {
  return (
    isObject(value) &&
    typeof value.result === "string" &&
    Object.hasOwn(observationResults, value.result) &&
    isTimestamp(value.observedAt) &&
    (value.observedRatio === null || ratio(value.observedRatio)) &&
    (value.deploymentId === null || isUuid(value.deploymentId)) &&
    (value.baselineRestored === null || typeof value.baselineRestored === "boolean")
  );
}

function isOperation(value: unknown): value is DeploymentOperation {
  return (
    isObject(value) &&
    isUuid(value.deploymentOperationId) &&
    isUuid(value.releaseId) &&
    (value.action === "promote" || value.action === "rollback") &&
    ratio(value.targetRatio) &&
    (value.action === "rollback" ? value.targetRatio === 0 : value.targetRatio > 0) &&
    typeof value.status === "string" &&
    Object.hasOwn(operationStatuses, value.status) &&
    (value.dispatchError === undefined ||
      (value.dispatchError === "RELEASE_SOURCES_BLOCKED" &&
        value.status === "failed" &&
        value.action === "promote")) &&
    (value.observation === undefined ||
      (isObservation(value.observation) &&
        (value.observation.result !== "applied" ||
          (value.observation.deploymentId !== null &&
            value.observation.observedRatio === value.targetRatio &&
            (value.action === "promote" || value.observation.baselineRestored === true)))))
  );
}

export function checkedOperation(value: unknown, binding: OperationBinding): DeploymentOperation {
  if (
    !isOperation(value) ||
    (binding.operationId !== undefined &&
      !sameId(value.deploymentOperationId, binding.operationId)) ||
    (binding.releaseId !== undefined && !sameId(value.releaseId, binding.releaseId)) ||
    (binding.action !== undefined && value.action !== binding.action) ||
    (binding.targetRatio !== undefined && value.targetRatio !== binding.targetRatio)
  )
    throw new OpsError("执行回执与原发布申请或操作不一致。");
  return value;
}

export async function readOperation(
  context: Context,
  operationId: string,
  releaseId?: string,
): Promise<DeploymentOperation> {
  const { data } = await request(context, `/ops/deployment-operations/${operationId}`);
  return checkedOperation(data, { operationId, releaseId });
}

export function operationStatus(operation: DeploymentOperation): string {
  return operation.dispatchError === "RELEASE_SOURCES_BLOCKED"
    ? "本机数据授权受阻，放量未发给执行方。"
    : operationStatuses[operation.status];
}

export function operationFacts(operation: DeploymentOperation): HTMLElement[] {
  const action = operation.action === "rollback" ? "回滚" : `放量至 ${operation.targetRatio}%`;
  const lines = [
    element("p", `${action} · ${operation.deploymentOperationId}`, "ops-note"),
    element("p", operationStatus(operation), "ops-note"),
  ];
  const observation = operation.observation;
  if (observation) {
    lines.push(
      element(
        "p",
        `实际观测 ${observationResults[observation.result]} · ${date(observation.observedAt)}`,
        "ops-note",
      ),
      element(
        "p",
        `本次回执流量 ${observation.observedRatio === null ? "未报告" : `${observation.observedRatio}%`}`,
        "ops-note",
      ),
    );
    if (observation.deploymentId)
      lines.push(element("p", `回执部署 ${observation.deploymentId}`, "ops-note"));
    if (operation.action === "rollback" && observation.baselineRestored !== null)
      lines.push(
        element(
          "p",
          `回执报告的基线恢复 ${observation.baselineRestored ? "已恢复" : "未恢复"}`,
          "ops-note",
        ),
      );
  }
  return lines;
}
