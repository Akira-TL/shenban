import { isEmptyGrantMeta } from "../grants/api/metadata.ts";
import {
  isList,
  isObject,
  isUuid,
  onlyKeys,
  sameId,
  sameSet,
  unique,
} from "../grants/api/primitives.ts";
import { memberInvitationRequest } from "../member-invitations/http.ts";

const resourceTypes = [
  "child_profile",
  "recordings",
  "expression_records",
  "recognition_profiles",
  "voice_profiles",
] as const;
export type ResourceType = (typeof resourceTypes)[number];

export interface DeletionScope {
  readonly childId: string;
  readonly resourceTypes: readonly ResourceType[];
  readonly voiceVersionId?: string;
}

export interface RequestScope extends DeletionScope {
  readonly csrfToken: string;
}

export const inventoryLabels = {
  child_profile: "儿童档案",
  guardian_relationships: "监护关联",
  avatar_assets: "头像资料",
  purpose_consents: "用途同意记录",
  object_grants: "协同授权记录",
  custom_scenes: "自定义场景",
  reading_progress: "绘本阅读进度",
  reading_drafts: "绘本工具草稿",
  family_observations: "家庭观察",
  assessment_tasks: "专业评估任务",
  assessment_report_versions: "评估报告版本",
  report_exports: "报告导出任务",
  training_plan_versions: "训练计划版本",
  recording_entries: "登记的录音",
  recording_uploads: "未完成的录音上传",
  expression_sessions: "表达会话",
  expression_recognition_jobs: "表达识别任务",
  expression_records: "表达记录",
  expression_record_versions: "表达记录版本",
  playback_attempts: "播报记录",
  expression_export_files: "已生成的表达导出",
  active_expression_exports: "待核对的在途表达导出",
  recognition_samples: "个人识别样本",
  voice_samples: "个人声线样本",
  voice_model_jobs: "个人声线生成任务",
  voice_profile_versions: "个人声线版本",
  adaptation_jobs: "个人识别适配任务",
  recognition_model_references: "个人识别模型引用",
} as const;

export const reviewLabels = {
  retention_policy: "保留例外须依据正式隐私政策核对。",
  backup_recovery: "备份及恢复中的资料处置待核对。",
  recognition_model_disposition: "此范围包含个人适配任务。正式模型影响仍需独立核对。",
  voice_model_disposition: "个人声线模型的处置待核对。",
} as const;

interface ImpactEntry {
  readonly resource: keyof typeof inventoryLabels;
  readonly count: number;
}

export interface ImpactSummary {
  readonly inventory: readonly ImpactEntry[];
  readonly pendingReview: readonly (keyof typeof reviewLabels)[];
}

export interface DeletionSubject {
  readonly childId: string;
  readonly nickname: string;
  readonly state: "active" | "archived" | "erasing" | "erased";
}

interface DeletionPreview extends DeletionScope {
  readonly impactSummary: ImpactSummary;
}

export function sameDeletionScope(expected: DeletionScope, actual: DeletionScope): boolean {
  const version = expected.voiceVersionId;
  const actualVersion = actual.voiceVersionId;
  return (
    sameId(actual.childId, expected.childId) &&
    sameSet(actual.resourceTypes, expected.resourceTypes) &&
    (version === undefined
      ? actualVersion === undefined
      : actualVersion !== undefined && sameId(actualVersion, version))
  );
}

function isDeletionSubject(value: unknown): value is DeletionSubject {
  return (
    isObject(value) &&
    onlyKeys(value, ["childId", "nickname", "state"]) &&
    "childId" in value &&
    isUuid(value.childId) &&
    "nickname" in value &&
    typeof value.nickname === "string" &&
    value.nickname.length > 0 &&
    "state" in value &&
    (value.state === "active" ||
      value.state === "archived" ||
      value.state === "erasing" ||
      value.state === "erased")
  );
}

export async function readDeletionSubjects(
  signal: AbortSignal,
): Promise<readonly DeletionSubject[]> {
  const { data } = await memberInvitationRequest(
    "/deletion-requests/subjects",
    (value): value is readonly DeletionSubject[] =>
      isList(value, isDeletionSubject) &&
      unique(value.map((subject) => subject.childId.toLowerCase())),
    new Headers(),
    signal,
    undefined,
    { metaGuard: isEmptyGrantMeta },
  );
  return data;
}

export function isResourceType(value: unknown): value is ResourceType {
  return resourceTypes.some((resource) => resource === value);
}

function isImpactEntry(value: unknown): value is ImpactEntry {
  return (
    isObject(value) &&
    onlyKeys(value, ["resource", "count"]) &&
    "resource" in value &&
    typeof value.resource === "string" &&
    Object.hasOwn(inventoryLabels, value.resource) &&
    "count" in value &&
    typeof value.count === "number" &&
    Number.isSafeInteger(value.count) &&
    value.count >= 0
  );
}

function isReview(value: unknown): value is keyof typeof reviewLabels {
  return typeof value === "string" && Object.hasOwn(reviewLabels, value);
}

export function isImpactSummary(impactSummary: unknown): impactSummary is ImpactSummary {
  return (
    isObject(impactSummary) &&
    onlyKeys(impactSummary, ["inventory", "pendingReview"]) &&
    "inventory" in impactSummary &&
    isList(impactSummary.inventory, isImpactEntry) &&
    impactSummary.inventory.length > 0 &&
    unique(impactSummary.inventory.map((item) => item.resource)) &&
    "pendingReview" in impactSummary &&
    isList(impactSummary.pendingReview, isReview) &&
    unique(impactSummary.pendingReview)
  );
}

function isPreview(value: unknown): value is DeletionPreview {
  if (
    !isObject(value) ||
    !onlyKeys(value, ["childId", "resourceTypes", "impactSummary", "voiceVersionId"]) ||
    !("childId" in value && "resourceTypes" in value && "impactSummary" in value)
  )
    return false;
  const { impactSummary, resourceTypes: scopes } = value;
  return (
    isUuid(value.childId) &&
    isList(scopes, isResourceType) &&
    scopes.length > 0 &&
    unique(scopes) &&
    (!("voiceVersionId" in value) ||
      (scopes.length === 1 && scopes[0] === "voice_profiles" && isUuid(value.voiceVersionId))) &&
    isImpactSummary(impactSummary)
  );
}

export async function readDeletionImpact(
  scope: RequestScope,
  signal: AbortSignal,
): Promise<ImpactSummary> {
  const { csrfToken, ...body } = scope;
  const headers = new Headers({ "Content-Type": "application/json", "X-CSRF-Token": csrfToken });
  const { data } = await memberInvitationRequest(
    "/deletion-requests/preview",
    isPreview,
    headers,
    signal,
    body,
    { expectedStatus: 200, metaGuard: isEmptyGrantMeta },
  );
  if (!sameDeletionScope(scope, data)) throw new Error("影响清单的儿童或资料范围不一致。");
  return data.impactSummary;
}
