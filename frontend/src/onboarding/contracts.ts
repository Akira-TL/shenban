export type DataOrigin = "synthetic" | "real";
export type Gender = "boy" | "girl" | "undisclosed";

export interface ProfileRules {
  readonly nicknameLimit: number;
  readonly minAge: number;
  readonly maxAge: number;
  readonly timezone: string;
}

export interface PolicyDocument {
  readonly documentId: string;
  readonly title: string;
  readonly text: string;
}

export interface OnboardingContext {
  readonly available: boolean;
  readonly dataOrigin: DataOrigin;
  readonly rules: ProfileRules | null;
  readonly documents: readonly PolicyDocument[];
  readonly policyVersion: string | null;
  readonly reason: string | null;
  readonly photoStagingAllowed?: boolean;
}

export interface ChildProfile {
  readonly nickname: string;
  readonly birthDate?: string;
  readonly ageYears?: number;
  readonly gender: Gender;
  readonly avatarAssetId?: string;
}

export interface PrepareRequest {
  readonly operationId: string;
  readonly profile: ChildProfile;
  readonly verificationRef: string;
  readonly policyVersion: string;
  readonly service: boolean;
  readonly modelImprovement: boolean;
}

export interface PreparedConsent {
  readonly consentId: string;
  readonly operationId: string;
  readonly expiresAt: string;
  readonly status: "prepared";
}

export interface OperationStatus {
  readonly operationId: string;
  readonly status: "prepared" | "completed" | "expired";
  readonly childId?: string | null;
}

export interface Child {
  readonly childId: string;
  readonly ownerFamilyId: string;
  readonly nickname: string;
  readonly birthDate: string | null;
  readonly ageYears: number | null;
  readonly gender: Gender;
  readonly avatarAssetId: string | null;
  readonly status: "active" | "archived";
  readonly revision: number;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly createdBy: string;
  readonly dataOrigin: DataOrigin;
  readonly capabilities: readonly string[];
}

export interface ResponseMeta {
  readonly requestId: string;
  readonly serverTime: string;
}

export interface ApiResponse<T> {
  readonly data: T;
  readonly meta: ResponseMeta;
}

export interface FieldError {
  readonly field: string;
  readonly code: string;
  readonly message: string;
}

export function isText(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function isTimestamp(value: unknown): value is string {
  return isText(value) && Number.isFinite(Date.parse(value));
}

function isInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function isOrigin(value: unknown): value is DataOrigin {
  return value === "synthetic" || value === "real";
}

export function isGender(value: unknown): value is Gender {
  return value === "boy" || value === "girl" || value === "undisclosed";
}

function isRules(value: unknown): value is ProfileRules {
  if (
    typeof value !== "object" ||
    value === null ||
    !("nicknameLimit" in value) ||
    !isInteger(value.nicknameLimit) ||
    value.nicknameLimit < 1 ||
    !("minAge" in value) ||
    !isInteger(value.minAge) ||
    !("maxAge" in value) ||
    !isInteger(value.maxAge) ||
    value.maxAge < value.minAge ||
    !("timezone" in value) ||
    !isText(value.timezone)
  )
    return false;
  try {
    new Intl.DateTimeFormat("zh-CN", { timeZone: value.timezone }).format();
    return true;
  } catch {
    return false;
  }
}

function isDocument(value: unknown): value is PolicyDocument {
  return (
    typeof value === "object" &&
    value !== null &&
    "documentId" in value &&
    isText(value.documentId) &&
    "title" in value &&
    isText(value.title) &&
    "text" in value &&
    isText(value.text)
  );
}

export function isContext(value: unknown): value is OnboardingContext {
  return (
    typeof value === "object" &&
    value !== null &&
    "available" in value &&
    typeof value.available === "boolean" &&
    "dataOrigin" in value &&
    isOrigin(value.dataOrigin) &&
    "rules" in value &&
    (value.rules === null || isRules(value.rules)) &&
    "documents" in value &&
    Array.isArray(value.documents) &&
    value.documents.every(isDocument) &&
    "policyVersion" in value &&
    (value.policyVersion === null || isText(value.policyVersion)) &&
    "reason" in value &&
    (value.reason === null || typeof value.reason === "string") &&
    (!("photoStagingAllowed" in value) || typeof value.photoStagingAllowed === "boolean")
  );
}

export function isPrepared(value: unknown): value is PreparedConsent {
  return (
    typeof value === "object" &&
    value !== null &&
    "consentId" in value &&
    isText(value.consentId) &&
    "operationId" in value &&
    isText(value.operationId) &&
    "expiresAt" in value &&
    isTimestamp(value.expiresAt) &&
    "status" in value &&
    value.status === "prepared"
  );
}

export function isOperation(value: unknown): value is OperationStatus {
  return (
    typeof value === "object" &&
    value !== null &&
    "operationId" in value &&
    isText(value.operationId) &&
    "status" in value &&
    (value.status === "prepared" || value.status === "completed" || value.status === "expired") &&
    (!("childId" in value) || value.childId === null || isText(value.childId)) &&
    (value.status !== "completed" || ("childId" in value && isText(value.childId)))
  );
}

export function isChild(value: unknown): value is Child {
  return (
    typeof value === "object" &&
    value !== null &&
    "childId" in value &&
    isText(value.childId) &&
    "ownerFamilyId" in value &&
    isText(value.ownerFamilyId) &&
    "nickname" in value &&
    isText(value.nickname) &&
    "birthDate" in value &&
    (value.birthDate === null || isText(value.birthDate)) &&
    "ageYears" in value &&
    (value.ageYears === null || isInteger(value.ageYears)) &&
    "gender" in value &&
    isGender(value.gender) &&
    "avatarAssetId" in value &&
    (value.avatarAssetId === null || isText(value.avatarAssetId)) &&
    "status" in value &&
    (value.status === "active" || value.status === "archived") &&
    "revision" in value &&
    isInteger(value.revision) &&
    "createdAt" in value &&
    isTimestamp(value.createdAt) &&
    "updatedAt" in value &&
    isTimestamp(value.updatedAt) &&
    "createdBy" in value &&
    isText(value.createdBy) &&
    "dataOrigin" in value &&
    isOrigin(value.dataOrigin) &&
    "capabilities" in value &&
    Array.isArray(value.capabilities) &&
    value.capabilities.every(isText)
  );
}

export function isResponse<T>(
  value: unknown,
  guard: (data: unknown) => data is T,
): value is ApiResponse<T> {
  return (
    typeof value === "object" &&
    value !== null &&
    "data" in value &&
    guard(value.data) &&
    "meta" in value &&
    typeof value.meta === "object" &&
    value.meta !== null &&
    "requestId" in value.meta &&
    isText(value.meta.requestId) &&
    "serverTime" in value.meta &&
    isTimestamp(value.meta.serverTime)
  );
}
