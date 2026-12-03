import { digest, isSplit, type Split } from "../ops-datasets/contracts.ts";
import {
  isCount,
  isText,
  isTimestamp,
  isUuid,
  listOf,
  object,
  optional,
} from "../ops-datasets/shared.ts";

export const statuses = {
  pending_dispatch: "待调度",
  queued: "排队中",
  running: "运行中",
  cancel_requested: "已请求停止",
  cancelled: "已取消",
  failed: "失败",
  succeeded: "已完成",
};
export const families = {
  general_asr: "共用语音识别",
  personal_asr: "个人语音识别",
  pronunciation: "发音分析",
  tts: "语音合成",
};
export type Status = keyof typeof statuses;
export type Family = keyof typeof families;

export interface Profile {
  readonly modelFamily: Family;
  readonly codeCommits: readonly string[];
  readonly maxEpochs: number;
  readonly maxBatchSize: number;
  readonly maxLearningRate: number;
}

export interface Options {
  readonly schedulerConfigured: boolean;
  readonly evaluationInputConfigured: boolean;
  readonly profiles: readonly Profile[];
}

interface FixedDataset {
  readonly datasetVersionId: string;
  readonly split: Split;
  readonly manifestHash: string;
  readonly consentSnapshotId: string;
  readonly isolationReportId: string;
  readonly sampleCount: number;
  readonly validUntil: string;
}

interface RunInput {
  readonly modelFamily: Family;
  readonly seed: number;
  readonly codeCommit: string;
  readonly recipeRef: string;
  readonly trainingPolicyRef: string;
  readonly training: FixedDataset;
  readonly evaluationOnly: FixedDataset | null;
  readonly parameters: {
    readonly epochs: number;
    readonly batchSize: number;
    readonly learningRate: number;
  };
}

interface Log {
  readonly sequence: number;
  readonly occurredAt: string;
  readonly event: string;
}

interface Artifact {
  readonly artifactId: string;
  readonly artifactHash: string;
  readonly evaluationReportId: string | null;
}

export interface Run {
  readonly runId: string;
  readonly projectId: string;
  readonly parentRunId: string | null;
  readonly name: string;
  readonly status: Status;
  readonly schedulerHealth: "unconfigured" | "pending" | "available" | "unknown";
  readonly schedulerStatus: Status | null;
  readonly input: RunInput;
  readonly inputDigest: string;
  readonly observedAt: string | null;
  readonly progress: number | null;
  readonly logs: readonly Log[];
  readonly artifact: Artifact | null;
  readonly errorCode: string | null;
  readonly inputsBlocked: boolean;
  readonly cancellationReason?: "requested" | "inputs_blocked";
  readonly revision: number;
  readonly createdAt: string;
  readonly updatedAt: string;
}

function family(value: unknown): value is Family {
  return typeof value === "string" && Object.hasOwn(families, value);
}

function status(value: unknown): value is Status {
  return typeof value === "string" && Object.hasOwn(statuses, value);
}

function finite(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function commit(value: unknown): value is string {
  return typeof value === "string" && /^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(value);
}

function isProfile(value: unknown): value is Profile {
  return (
    object(value) &&
    family(value.modelFamily) &&
    listOf(value.codeCommits, commit) &&
    isCount(value.maxEpochs) &&
    isCount(value.maxBatchSize) &&
    finite(value.maxLearningRate)
  );
}

export function isOptions(value: unknown): value is Options {
  return (
    object(value) &&
    typeof value.schedulerConfigured === "boolean" &&
    typeof value.evaluationInputConfigured === "boolean" &&
    listOf(value.profiles, isProfile)
  );
}

function dataset(value: unknown): value is FixedDataset {
  return (
    object(value) &&
    isUuid(value.datasetVersionId) &&
    isSplit(value.split) &&
    digest(value.manifestHash) &&
    isUuid(value.consentSnapshotId) &&
    isUuid(value.isolationReportId) &&
    isCount(value.sampleCount) &&
    isTimestamp(value.validUntil)
  );
}

function input(value: unknown): value is RunInput {
  return (
    object(value) &&
    family(value.modelFamily) &&
    isCount(value.seed) &&
    commit(value.codeCommit) &&
    isUuid(value.recipeRef) &&
    isUuid(value.trainingPolicyRef) &&
    dataset(value.training) &&
    value.training.split === "train" &&
    optional(value.evaluationOnly, dataset) &&
    (value.evaluationOnly === null || value.evaluationOnly.split === "validation") &&
    object(value.parameters) &&
    isCount(value.parameters.epochs) &&
    isCount(value.parameters.batchSize) &&
    finite(value.parameters.learningRate)
  );
}

function log(value: unknown): value is Log {
  return (
    object(value) && isCount(value.sequence) && isTimestamp(value.occurredAt) && isText(value.event)
  );
}

function artifact(value: unknown): value is Artifact {
  return (
    object(value) &&
    isUuid(value.artifactId) &&
    digest(value.artifactHash) &&
    optional(value.evaluationReportId, isUuid)
  );
}

export function isRun(value: unknown): value is Run {
  return (
    object(value) &&
    isUuid(value.runId) &&
    isUuid(value.projectId) &&
    optional(value.parentRunId, isUuid) &&
    isText(value.name) &&
    status(value.status) &&
    optional(value.schedulerStatus, status) &&
    (value.status !== "cancelled" || value.schedulerStatus === "cancelled") &&
    (value.schedulerHealth === "unconfigured" ||
      value.schedulerHealth === "pending" ||
      value.schedulerHealth === "available" ||
      value.schedulerHealth === "unknown") &&
    input(value.input) &&
    digest(value.inputDigest) &&
    optional(value.observedAt, isTimestamp) &&
    (value.progress === null ||
      (finite(value.progress) && value.progress >= 0 && value.progress <= 100)) &&
    listOf(value.logs, log) &&
    optional(value.artifact, artifact) &&
    optional(value.errorCode, isText) &&
    typeof value.inputsBlocked === "boolean" &&
    (value.cancellationReason === undefined ||
      value.cancellationReason === "requested" ||
      value.cancellationReason === "inputs_blocked") &&
    isCount(value.revision) &&
    isTimestamp(value.createdAt) &&
    isTimestamp(value.updatedAt)
  );
}

export function schedulerLabel(run: Run): string {
  if (run.schedulerHealth === "unconfigured") return "调度服务未配置";
  if (run.schedulerHealth === "unknown") return "当前调度状态待核对";
  if (!run.schedulerStatus) return "等待调度回执";
  return statuses[run.schedulerStatus];
}
