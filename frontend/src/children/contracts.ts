import { isChild, isContext, isResponse } from "../onboarding/contracts.ts";
import type {
  ApiResponse,
  Child,
  FieldError,
  Gender,
  OnboardingContext,
  ProfileRules,
} from "../onboarding/contracts.ts";

export type { Child, FieldError } from "../onboarding/contracts.ts";
export type ChildAction = "update" | "archive";

export interface ManagementRules extends ProfileRules {
  readonly allowLastArchive: boolean;
}

export interface ManagementContext extends OnboardingContext {
  readonly rules: ManagementRules | null;
}

export function isManagementContext(value: unknown): value is ManagementContext {
  return (
    isContext(value) &&
    (value.rules === null ||
      ("allowLastArchive" in value.rules && typeof value.rules.allowLastArchive === "boolean"))
  );
}

export interface ListReply extends ApiResponse<readonly Child[]> {
  readonly meta: ApiResponse<readonly Child[]>["meta"] & {
    readonly nextCursor: string | null;
    readonly hasMore: boolean;
  };
}

export interface UpdateBody {
  readonly nickname?: string;
  readonly gender?: Gender;
  readonly birthDate?: string | null;
  readonly ageYears?: number;
  readonly avatarAssetId?: string | null;
  readonly expectedRevision: number;
}

export interface ArchiveBody {
  readonly reason: string;
  readonly expectedRevision: number;
}

export interface TrainingLimit {
  readonly childId: string;
  readonly maxMinutes: number | null;
  readonly revision: number;
}

export function isTrainingMinutes(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 1 && value <= 60;
}

export function isTrainingLimit(value: unknown): value is TrainingLimit {
  return (
    typeof value === "object" &&
    value !== null &&
    "childId" in value &&
    isUuid(value.childId) &&
    "maxMinutes" in value &&
    (value.maxMinutes === null || isTrainingMinutes(value.maxMinutes)) &&
    "revision" in value &&
    typeof value.revision === "number" &&
    Number.isSafeInteger(value.revision) &&
    value.revision >= 0
  );
}

export interface PendingOperation {
  readonly operationId: string;
  readonly childId: string;
  readonly action: ChildAction;
}

export interface CompletedOperation extends PendingOperation {
  readonly status: "completed";
  readonly result: Child;
}

export interface MutationReply extends ApiResponse<Child> {
  readonly meta: ApiResponse<Child>["meta"] & { readonly operationId: string };
}

export interface UploadedAvatar {
  readonly assetId: string;
  readonly width: number;
  readonly height: number;
  readonly byteSize: number;
  readonly mimeType: "image/webp";
  readonly dataOrigin: "synthetic" | "real";
}

export function isUuid(value: unknown): value is string {
  return (
    typeof value === "string" &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value)
  );
}

export function isChildren(value: unknown): value is readonly Child[] {
  return Array.isArray(value) && value.every(isChild);
}

export function isListReply(value: unknown): value is ListReply {
  return (
    isResponse(value, isChildren) &&
    "nextCursor" in value.meta &&
    (value.meta.nextCursor === null || typeof value.meta.nextCursor === "string") &&
    "hasMore" in value.meta &&
    typeof value.meta.hasMore === "boolean" &&
    (!value.meta.hasMore || (typeof value.meta.nextCursor === "string" && !!value.meta.nextCursor))
  );
}

export function isPending(value: unknown): value is PendingOperation {
  return (
    typeof value === "object" &&
    value !== null &&
    "operationId" in value &&
    isUuid(value.operationId) &&
    "childId" in value &&
    isUuid(value.childId) &&
    "action" in value &&
    (value.action === "update" || value.action === "archive")
  );
}

export function isCompleted(value: unknown): value is CompletedOperation {
  return (
    isPending(value) &&
    "status" in value &&
    value.status === "completed" &&
    "result" in value &&
    isChild(value.result) &&
    value.result.childId === value.childId &&
    value.result.status === (value.action === "archive" ? "archived" : "active")
  );
}

export function isMutationReply(value: unknown): value is MutationReply {
  return (
    isResponse(value, isChild) && "operationId" in value.meta && isUuid(value.meta.operationId)
  );
}

export function isUploadedAvatar(value: unknown): value is UploadedAvatar {
  return (
    typeof value === "object" &&
    value !== null &&
    "assetId" in value &&
    isUuid(value.assetId) &&
    "width" in value &&
    value.width === 512 &&
    "height" in value &&
    value.height === 512 &&
    "byteSize" in value &&
    typeof value.byteSize === "number" &&
    Number.isSafeInteger(value.byteSize) &&
    value.byteSize > 0 &&
    value.byteSize <= 800 * 1024 &&
    "mimeType" in value &&
    value.mimeType === "image/webp" &&
    "dataOrigin" in value &&
    (value.dataOrigin === "synthetic" || value.dataOrigin === "real")
  );
}

export interface ErrorDetails {
  readonly message: string;
  readonly fields: readonly FieldError[];
  readonly requestId: string | null;
  readonly currentRevision: number | null;
}

export function errorDetails(value: unknown): ErrorDetails | null {
  if (typeof value !== "object" || value === null || !("error" in value)) return null;
  const error = value.error;
  if (typeof error !== "object" || error === null) return null;
  const fields: FieldError[] = [];
  if ("fieldErrors" in error && Array.isArray(error.fieldErrors)) {
    for (const item of error.fieldErrors as readonly unknown[]) {
      if (
        typeof item === "object" &&
        item !== null &&
        "field" in item &&
        typeof item.field === "string" &&
        "code" in item &&
        typeof item.code === "string" &&
        "message" in item &&
        typeof item.message === "string"
      )
        fields.push({ field: item.field, code: item.code, message: item.message });
    }
  }
  const revision = "currentRevision" in error ? error.currentRevision : null;
  const requestId = "requestId" in error ? error.requestId : null;
  return {
    message:
      "message" in error && typeof error.message === "string" ? error.message : "这次请求未完成。",
    fields,
    requestId:
      typeof requestId === "string" && /^[\w.:-]{1,120}$/.test(requestId) ? requestId : null,
    currentRevision:
      typeof revision === "number" && Number.isSafeInteger(revision) && revision >= 0
        ? revision
        : null,
  };
}
