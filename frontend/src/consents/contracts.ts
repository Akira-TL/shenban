export type ConsentPurpose =
  "service" | "recognition_adaptation" | "voice_synthesis" | "model_improvement";

export type DataOrigin = "synthetic" | "real";

export interface Consent {
  readonly consentId: string;
  readonly childId: string;
  readonly guardianId: string;
  readonly purpose: ConsentPurpose;
  readonly policyVersion: string;
  readonly evidenceRef: string;
  readonly grantedAt: string;
  readonly expiresAt: string | null;
  readonly revokedAt: string | null;
  readonly revision: number;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly createdBy: string;
  readonly dataOrigin: DataOrigin;
}

export interface ConsentDocument {
  readonly documentId: string;
  readonly title: string;
  readonly text: string;
}

export interface ConsentPolicy {
  readonly available: boolean;
  readonly purpose: ConsentPurpose;
  readonly dataOrigin: DataOrigin;
  readonly policyVersion?: string | null;
  readonly documents: readonly ConsentDocument[];
  readonly provisional: boolean;
  readonly approvalRef?: string | null;
  readonly approvedAt?: string | null;
  readonly reason?: string | null;
}

export interface ConsentContext extends ConsentPolicy {
  readonly childId: string;
  readonly currentConsent?: Consent | null;
  readonly currentRevision: number;
}

export interface ConsentPolicySnapshot extends ConsentPolicy {
  readonly consentId: string;
  readonly childId: string;
}

export interface CreateConsentBody {
  readonly purpose: ConsentPurpose;
  readonly policyVersion: string;
  readonly evidenceRef: string;
  readonly expiresAt?: string | null;
}

export interface ConsentOperation {
  readonly operationId: string;
  readonly childId: string;
  readonly status: "completed";
  readonly result: Consent;
}

export interface RevokedConsent extends Consent {
  readonly impactJobId: string;
}

export interface ApiMeta {
  readonly requestId: string;
  readonly serverTime: string;
  readonly revision?: number | null;
  readonly nextCursor?: string | null;
  readonly hasMore?: boolean;
  readonly operationId?: string | null;
}

export interface ApiResponse<T> {
  readonly data: T;
  readonly meta: ApiMeta;
}

export interface ConsentPageOptions {
  readonly includeHistory?: boolean;
  readonly limit?: number;
  readonly cursor?: string;
}

export interface ConsentPageResponse extends ApiResponse<readonly Consent[]> {
  readonly meta: ApiMeta &
    (
      | { readonly hasMore: true; readonly nextCursor: string }
      | { readonly hasMore: false; readonly nextCursor: null }
    );
}

export interface CreatedConsentResponse extends ApiResponse<Consent> {
  readonly meta: ApiMeta & {
    readonly operationId: string;
    readonly revision: number;
  };
}

export interface ConsentFieldError {
  readonly field: string;
  readonly code: string;
  readonly message: string;
}

export interface ConsentErrorDetails {
  readonly code: string;
  readonly message: string;
  readonly fieldErrors: readonly ConsentFieldError[];
  readonly retryable: boolean;
  readonly requestId: string;
  readonly currentRevision?: number | null;
}

export interface ConsentPolicyDialogOptions {
  readonly signal?: AbortSignal;
  readonly expectedUserId: string;
}
