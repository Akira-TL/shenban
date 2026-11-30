export const roleNames = {
  child: "儿童",
  guardian: "监护人",
  therapist: "康复师",
  collaborator: "协同人员",
  teacher: "教师",
  algorithm: "算法研发",
  annotator: "数据标注",
  support: "运营支持",
  reviewer: "审核员",
  release_executor: "发布执行人",
  admin: "管理员",
} as const;

export type Role = keyof typeof roleNames;

export interface Membership {
  readonly membershipId: string;
  readonly userId: string;
  readonly orgId: string;
  readonly role: Role;
  readonly resources: readonly string[];
  readonly actions: readonly string[];
  readonly status: string;
  readonly expiresAt: string;
  readonly revision: number;
}

export interface Identity {
  readonly userId: string;
  readonly identityProvider: string;
  readonly identitySubject: string;
  readonly displayName: string;
  readonly status: string;
  readonly verifiedAt: string | null;
  readonly roles: readonly Role[];
  readonly memberships: readonly Membership[];
  readonly guardianChildIds: readonly string[];
  readonly capabilities: readonly string[];
}

export interface SessionMetadata {
  readonly requestId: string;
  readonly serverTime: string;
  readonly sessionId: string;
  readonly sessionExpiresAt: string;
  readonly csrfToken: string;
}

export interface IdentityResponse {
  readonly data: Identity;
  readonly meta: SessionMetadata;
}

interface FieldError {
  readonly field: string;
  readonly code: string;
  readonly message: string;
}

export interface ErrorResponse {
  readonly error: {
    readonly code: string;
    readonly message: string;
    readonly fieldErrors: readonly FieldError[];
    readonly retryable: boolean;
    readonly requestId: string;
  };
}

export interface Notice {
  readonly tone: "error" | "success" | "info";
  readonly message: string;
  readonly requestId: string | null;
  readonly credentialError: boolean;
  readonly retryAt: number | null;
}

export type AccountState =
  | { readonly phase: "restoring"; readonly notice: null }
  | { readonly phase: "unavailable"; readonly notice: Notice }
  | { readonly phase: "signedOut" | "signingIn"; readonly notice: Notice | null }
  | {
      readonly phase: "signedIn" | "refreshing" | "signingOut";
      readonly session: IdentityResponse;
      readonly notice: Notice | null;
    };

function isString(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function isTimestamp(value: unknown): value is string {
  return isString(value) && Number.isFinite(Date.parse(value));
}

function isStringArray(value: unknown): value is readonly string[] {
  return Array.isArray(value) && value.every((item: unknown) => isString(item));
}

function isRole(value: unknown): value is Role {
  return typeof value === "string" && Object.hasOwn(roleNames, value);
}

function isMembership(value: unknown): value is Membership {
  return (
    typeof value === "object" &&
    value !== null &&
    "membershipId" in value &&
    isString(value.membershipId) &&
    "userId" in value &&
    isString(value.userId) &&
    "identityProvider" in value &&
    isString(value.identityProvider) &&
    "identitySubject" in value &&
    isString(value.identitySubject) &&
    "orgId" in value &&
    isString(value.orgId) &&
    "role" in value &&
    isRole(value.role) &&
    "resources" in value &&
    isStringArray(value.resources) &&
    "actions" in value &&
    isStringArray(value.actions) &&
    "status" in value &&
    isString(value.status) &&
    "expiresAt" in value &&
    isTimestamp(value.expiresAt) &&
    "revision" in value &&
    typeof value.revision === "number" &&
    Number.isInteger(value.revision) &&
    value.revision >= 0
  );
}

function isIdentity(value: unknown): value is Identity {
  return (
    typeof value === "object" &&
    value !== null &&
    "userId" in value &&
    isString(value.userId) &&
    "displayName" in value &&
    isString(value.displayName) &&
    "status" in value &&
    isString(value.status) &&
    "verifiedAt" in value &&
    (value.verifiedAt === null || isTimestamp(value.verifiedAt)) &&
    "roles" in value &&
    Array.isArray(value.roles) &&
    value.roles.every((role: unknown) => isRole(role)) &&
    "memberships" in value &&
    Array.isArray(value.memberships) &&
    value.memberships.every((membership: unknown) => isMembership(membership)) &&
    "guardianChildIds" in value &&
    isStringArray(value.guardianChildIds) &&
    "capabilities" in value &&
    isStringArray(value.capabilities)
  );
}

function isMetadata(value: unknown): value is SessionMetadata {
  return (
    typeof value === "object" &&
    value !== null &&
    "requestId" in value &&
    isString(value.requestId) &&
    "serverTime" in value &&
    isTimestamp(value.serverTime) &&
    "sessionId" in value &&
    isString(value.sessionId) &&
    "sessionExpiresAt" in value &&
    isTimestamp(value.sessionExpiresAt) &&
    "csrfToken" in value &&
    isString(value.csrfToken)
  );
}

export function isIdentityResponse(value: unknown): value is IdentityResponse {
  return (
    typeof value === "object" &&
    value !== null &&
    "data" in value &&
    isIdentity(value.data) &&
    "meta" in value &&
    isMetadata(value.meta)
  );
}

function isFieldError(value: unknown): value is FieldError {
  return (
    typeof value === "object" &&
    value !== null &&
    "field" in value &&
    isString(value.field) &&
    "code" in value &&
    isString(value.code) &&
    "message" in value &&
    isString(value.message)
  );
}

export function isErrorResponse(value: unknown): value is ErrorResponse {
  if (typeof value !== "object" || value === null || !("error" in value)) return false;
  const error = value.error;
  return (
    typeof error === "object" &&
    error !== null &&
    "code" in error &&
    isString(error.code) &&
    "message" in error &&
    isString(error.message) &&
    "fieldErrors" in error &&
    Array.isArray(error.fieldErrors) &&
    error.fieldErrors.every((field: unknown) => isFieldError(field)) &&
    "retryable" in error &&
    typeof error.retryable === "boolean" &&
    "requestId" in error &&
    isString(error.requestId)
  );
}
