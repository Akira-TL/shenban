import type {
  ApiMeta,
  ApiResponse,
  Consent,
  ConsentContext,
  ConsentDocument,
  ConsentErrorDetails,
  ConsentFieldError,
  ConsentOperation,
  ConsentPolicy,
  ConsentPolicySnapshot,
  ConsentPurpose,
  CreatedConsentResponse,
  CreateConsentBody,
  DataOrigin,
  RevokedConsent,
} from "./contracts.ts";

function isObject(value: unknown): value is object {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function isText(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

export function isIdentifier(value: unknown): value is string {
  return (
    typeof value === "string" &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value)
  );
}

export function isTimestamp(value: unknown): value is string {
  return (
    typeof value === "string" &&
    /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(value) &&
    Number.isFinite(Date.parse(value))
  );
}

function isRevision(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function isOrigin(value: unknown): value is DataOrigin {
  return value === "synthetic" || value === "real";
}

function nullable<T>(value: unknown, guard: (value: unknown) => value is T): value is T | null {
  return value === null || guard(value);
}

export function isConsentPurpose(value: unknown): value is ConsentPurpose {
  return (
    value === "service" ||
    value === "recognition_adaptation" ||
    value === "voice_synthesis" ||
    value === "model_improvement"
  );
}

export function isConsent(value: unknown): value is Consent {
  return (
    isObject(value) &&
    "consentId" in value &&
    isIdentifier(value.consentId) &&
    "childId" in value &&
    isIdentifier(value.childId) &&
    "guardianId" in value &&
    isIdentifier(value.guardianId) &&
    "purpose" in value &&
    isConsentPurpose(value.purpose) &&
    "policyVersion" in value &&
    isText(value.policyVersion) &&
    "evidenceRef" in value &&
    isText(value.evidenceRef) &&
    "grantedAt" in value &&
    isTimestamp(value.grantedAt) &&
    "expiresAt" in value &&
    nullable(value.expiresAt, isTimestamp) &&
    "revokedAt" in value &&
    nullable(value.revokedAt, isTimestamp) &&
    "revision" in value &&
    isRevision(value.revision) &&
    value.revision >= 1 &&
    "createdAt" in value &&
    isTimestamp(value.createdAt) &&
    "updatedAt" in value &&
    isTimestamp(value.updatedAt) &&
    "createdBy" in value &&
    isIdentifier(value.createdBy) &&
    "dataOrigin" in value &&
    isOrigin(value.dataOrigin)
  );
}

function isDocument(value: unknown): value is ConsentDocument {
  return (
    isObject(value) &&
    "documentId" in value &&
    isText(value.documentId) &&
    "title" in value &&
    isText(value.title) &&
    "text" in value &&
    isText(value.text)
  );
}

export function isConsentPolicy(value: unknown): value is ConsentPolicy {
  return (
    isObject(value) &&
    "available" in value &&
    typeof value.available === "boolean" &&
    "purpose" in value &&
    isConsentPurpose(value.purpose) &&
    "dataOrigin" in value &&
    isOrigin(value.dataOrigin) &&
    "documents" in value &&
    Array.isArray(value.documents) &&
    value.documents.every((item: unknown) => isDocument(item)) &&
    "provisional" in value &&
    typeof value.provisional === "boolean" &&
    (!("policyVersion" in value) || nullable(value.policyVersion, isText)) &&
    (!("approvalRef" in value) || nullable(value.approvalRef, isText)) &&
    (!("approvedAt" in value) || nullable(value.approvedAt, isTimestamp)) &&
    (!("reason" in value) || nullable(value.reason, isText))
  );
}

export function isConsentContext(value: unknown): value is ConsentContext {
  return (
    isConsentPolicy(value) &&
    "childId" in value &&
    isIdentifier(value.childId) &&
    "currentRevision" in value &&
    isRevision(value.currentRevision) &&
    (!("currentConsent" in value) || nullable(value.currentConsent, isConsent))
  );
}

export function isConsentPolicySnapshot(value: unknown): value is ConsentPolicySnapshot {
  return (
    isConsentPolicy(value) &&
    "consentId" in value &&
    isIdentifier(value.consentId) &&
    "childId" in value &&
    isIdentifier(value.childId)
  );
}

export function isConsentOperation(value: unknown): value is ConsentOperation {
  return (
    isObject(value) &&
    "operationId" in value &&
    isIdentifier(value.operationId) &&
    "childId" in value &&
    isIdentifier(value.childId) &&
    "status" in value &&
    value.status === "completed" &&
    "result" in value &&
    isConsent(value.result) &&
    value.result.childId === value.childId
  );
}

export function isRevokedConsent(value: unknown): value is RevokedConsent {
  return (
    isConsent(value) &&
    value.revokedAt !== null &&
    "impactJobId" in value &&
    isIdentifier(value.impactJobId)
  );
}

export function isConsentList(value: unknown): value is readonly Consent[] {
  return Array.isArray(value) && value.every((item: unknown) => isConsent(item));
}

function isReference(value: unknown): value is string {
  return (
    isText(value) &&
    value === value.trim() &&
    [...value].length <= 256 &&
    !/[\u0000-\u001f\u007f]/.test(value)
  );
}

export function isCreateConsentBody(value: unknown): value is CreateConsentBody {
  return (
    isObject(value) &&
    "purpose" in value &&
    isConsentPurpose(value.purpose) &&
    "policyVersion" in value &&
    isReference(value.policyVersion) &&
    "evidenceRef" in value &&
    isReference(value.evidenceRef) &&
    (!("expiresAt" in value) ||
      value.expiresAt === undefined ||
      nullable(value.expiresAt, isTimestamp))
  );
}

function isMeta(value: unknown): value is ApiMeta {
  return (
    isObject(value) &&
    "requestId" in value &&
    isText(value.requestId) &&
    "serverTime" in value &&
    isTimestamp(value.serverTime) &&
    (!("revision" in value) || nullable(value.revision, isRevision)) &&
    (!("nextCursor" in value) || nullable(value.nextCursor, isText)) &&
    (!("hasMore" in value) || typeof value.hasMore === "boolean") &&
    (!("operationId" in value) || nullable(value.operationId, isIdentifier))
  );
}

export function isConsentResponse<T>(
  value: unknown,
  guard: (data: unknown) => data is T,
): value is ApiResponse<T> {
  return (
    isObject(value) && "data" in value && guard(value.data) && "meta" in value && isMeta(value.meta)
  );
}

export function isCreatedConsentResponse(value: unknown): value is CreatedConsentResponse {
  return (
    isConsentResponse(value, isConsent) &&
    isIdentifier(value.meta.operationId) &&
    value.meta.revision === value.data.revision
  );
}

function isFieldError(value: unknown): value is ConsentFieldError {
  return (
    isObject(value) &&
    "field" in value &&
    isText(value.field) &&
    "code" in value &&
    isText(value.code) &&
    "message" in value &&
    isText(value.message)
  );
}

export function consentErrorDetails(value: unknown): ConsentErrorDetails | null {
  if (!isObject(value) || !("error" in value)) return null;
  const error = value.error;
  if (
    !isObject(error) ||
    !("code" in error) ||
    !isText(error.code) ||
    !("message" in error) ||
    !isText(error.message) ||
    !("fieldErrors" in error) ||
    !Array.isArray(error.fieldErrors) ||
    !error.fieldErrors.every((item: unknown) => isFieldError(item)) ||
    !("retryable" in error) ||
    typeof error.retryable !== "boolean" ||
    !("requestId" in error) ||
    !isText(error.requestId)
  )
    return null;
  let currentRevision: number | null = null;
  if ("currentRevision" in error) {
    if (!nullable(error.currentRevision, isRevision)) return null;
    currentRevision = error.currentRevision;
  }
  return {
    code: error.code,
    message: error.message,
    fieldErrors: error.fieldErrors,
    retryable: error.retryable,
    requestId: error.requestId,
    currentRevision,
  };
}
