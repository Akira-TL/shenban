import type { Role } from "../../account/contracts.ts";
import type { ConsentPurpose, DataOrigin } from "../../consents/contracts.ts";
import type { ApiMeta } from "../../member-invitations/contracts.ts";

export type { ConsentPurpose, DataOrigin, Role };
export type SubjectType = "person" | "organization";
export const grantScopes = [
  "report.read",
  "assessment.write",
  "plan.read",
  "plan.write",
  "progress.read",
  "audio.read",
] as const;
export type GrantScope = (typeof grantScopes)[number];
export type GrantStatus = "configured" | "active" | "revoked" | "expired";
export type EffectiveGrantStatus = GrantStatus | "blocked";

export interface GrantSubject {
  readonly subjectType: SubjectType;
  readonly subjectId: string;
  readonly displayName: string;
  readonly orgId: string;
  readonly organizationName: string;
  readonly role: Role | null;
  readonly membershipId: string | null;
  readonly membershipRevision: number | null;
}

export interface GrantRoleRule {
  readonly role: Role;
  readonly scopes: readonly GrantScope[];
}

export interface GrantPolicy {
  readonly available: boolean;
  readonly subject: GrantSubject;
  readonly dataOrigin: DataOrigin;
  readonly policyVersion: string | null;
  readonly provisional: boolean;
  readonly approvalRef: string | null;
  readonly approvedAt: string | null;
  readonly validUntil: string | null;
  readonly scopes: readonly GrantScope[];
  readonly purposes: readonly ConsentPurpose[];
  readonly roles: readonly GrantRoleRule[];
  readonly reason: string | null;
}

export interface PurposeConsent {
  readonly purpose: ConsentPurpose;
  readonly consentId: string;
  readonly policyVersion: string;
}

export interface GrantConfiguration {
  readonly scopes: readonly GrantScope[];
  readonly purposes: readonly ConsentPurpose[];
  readonly consentId: string;
  readonly purposeConsents: readonly PurposeConsent[];
  readonly expiresAt: string;
  readonly orgId: string;
}

export interface GrantView extends GrantConfiguration {
  readonly grantId: string;
  readonly childId: string;
  readonly guardianId: string;
  readonly subjectType: SubjectType;
  readonly subjectId: string;
  readonly subject: GrantSubject;
  readonly authorization: GrantConfiguration | null;
  readonly status: GrantStatus;
  readonly effectiveStatus: EffectiveGrantStatus;
  readonly effectivePurposes: readonly ConsentPurpose[];
  readonly effectiveScopes: readonly GrantScope[];
  readonly needsConfirmation: boolean;
  readonly revision: number;
  readonly grantVersion: number;
  readonly revocationEventId?: string;
  readonly policyVersion: string | null;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly dataOrigin: DataOrigin;
}

export interface GrantContext {
  readonly policy: GrantPolicy;
  readonly currentGrant: GrantView | null;
}

export interface GrantManagementContext {
  readonly childId: string;
  readonly guardianId: string;
  readonly relationshipId: string;
  readonly relationshipRevision: number;
  readonly relationshipRole: "primary";
  readonly relationshipVerified: true;
  readonly timezone: string;
  readonly dataOrigin: DataOrigin;
}

export interface GrantOperation {
  readonly operationId: string;
  readonly childId: string;
  readonly status: "completed";
  readonly result: GrantView;
}

export interface SaveGrant {
  readonly subjectType: SubjectType;
  readonly scopes: readonly GrantScope[];
  readonly purposes: readonly ConsentPurpose[];
  readonly consentId: string;
  readonly expiresAt: string;
  readonly status: "configured" | "active" | "revoked";
  readonly expectedRevision: number;
  readonly orgId?: string | null;
  readonly confirmPlanWrite?: boolean;
  readonly confirmAssessmentWrite?: boolean;
}

export interface GrantRequest {
  readonly childId: string;
  readonly expectedGuardianId?: string;
  readonly signal?: AbortSignal;
}

export interface GrantTarget extends GrantRequest {
  readonly subjectType: SubjectType;
  readonly subjectId: string;
  readonly orgId?: string | null;
}

export interface ReadGrantOptions extends GrantTarget {
  readonly minimumRevision?: number;
}

export interface GrantPageOptions extends GrantRequest {
  readonly limit?: number;
  readonly cursor?: string;
}

export type ListGrantOptions = Omit<GrantPageOptions, "cursor">;

export interface SaveGrantOptions extends GrantTarget {
  readonly body: SaveGrant;
  readonly idempotencyKey: string;
  readonly csrfToken: string;
}

export interface GrantOperationOptions extends GrantTarget {
  readonly operationId: string;
  readonly expectedRevision?: number;
}

export interface EmptyGrantMeta extends ApiMeta {
  readonly revision: null;
  readonly operationId: null;
  readonly nextCursor: null;
  readonly hasMore: false;
}

export type GrantPageMeta = ApiMeta & {
  readonly revision: null;
  readonly operationId: null;
} & (
    | { readonly hasMore: true; readonly nextCursor: string }
    | { readonly hasMore: false; readonly nextCursor: null }
  );

export interface GrantReadMeta extends ApiMeta {
  readonly revision: number;
  readonly operationId: null;
  readonly nextCursor: null;
  readonly hasMore: false;
}

export interface GrantWriteMeta extends ApiMeta {
  readonly revision: number;
  readonly operationId: string;
  readonly nextCursor: null;
  readonly hasMore: false;
}

export interface GrantReply<T, M extends ApiMeta = EmptyGrantMeta> {
  readonly data: T;
  readonly meta: M;
}

export type GrantContextReply = GrantReply<GrantContext>;
export type GrantManagementContextReply = GrantReply<GrantManagementContext>;
export type GrantPageReply = GrantReply<readonly GrantView[], GrantPageMeta>;
export type GrantReadReply = GrantReply<GrantView, GrantReadMeta>;
export type GrantWriteReply = GrantReply<GrantView, GrantWriteMeta>;
export type GrantOperationReply = GrantReply<GrantOperation>;

export type GrantFailureKind = "input" | "contract" | "network" | "response";
export type GrantInterruption = "aborted" | "timeout" | null;
export type GrantErrorField =
  keyof SaveGrant | "childId" | "subjectId" | "operationId" | "cursor" | "request";

export interface GrantFieldError {
  readonly field: GrantErrorField;
  readonly code: string;
  readonly message: string;
}

export interface GrantErrorOptions {
  readonly kind: GrantFailureKind;
  readonly status?: number;
  readonly requestId?: string | null;
  readonly code?: string | null;
  readonly currentRevision?: number | null;
  readonly retryable?: boolean;
  readonly retryAt?: number | null;
  readonly outcomeUnknown?: boolean;
  readonly interruption?: GrantInterruption;
  readonly fieldErrors?: readonly GrantFieldError[];
}
