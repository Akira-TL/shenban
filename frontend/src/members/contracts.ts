export type MemberRole =
  | "therapist"
  | "collaborator"
  | "teacher"
  | "algorithm"
  | "annotator"
  | "support"
  | "reviewer"
  | "release_executor"
  | "admin";

export type MemberStatus = "invited" | "active" | "suspended" | "expired";

export type MemberCursor = string & { readonly memberCursor: unique symbol };

export interface Member {
  readonly membershipId: string;
  readonly userId: string;
  readonly orgId: string;
  readonly role: MemberRole;
  readonly resources: readonly string[];
  readonly actions: readonly string[];
  readonly status: MemberStatus;
  readonly expiresAt: string;
  readonly revision: number;
  readonly displayName: string;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly createdBy: string;
}

export interface MemberPageOptions {
  readonly orgId: string;
  readonly q?: string;
  readonly role?: MemberRole;
  readonly status?: MemberStatus;
  readonly limit?: number;
  readonly cursor?: string;
}

interface MemberMetadata {
  readonly requestId: string;
  readonly serverTime: string;
  readonly revision?: number | null;
  readonly operationId?: string | null;
}

export type MemberPageMeta = MemberMetadata &
  (
    | { readonly hasMore: true; readonly nextCursor: MemberCursor }
    | { readonly hasMore: false; readonly nextCursor: null }
  );

export interface MemberPageResponse {
  readonly data: readonly Member[];
  readonly meta: MemberPageMeta;
}

export interface MemberFieldError {
  readonly field: string;
  readonly code: string;
  readonly message: string;
}

export interface MemberErrorDetails {
  readonly code: string;
  readonly requestId: string;
  readonly retryable: boolean;
  readonly fieldErrors: readonly MemberFieldError[];
  readonly currentRevision?: number | null;
}

export type MemberFailureKind = "input" | "http" | "network" | "timeout" | "aborted" | "contract";

export interface MemberErrorOptions {
  readonly status?: number;
  readonly kind?: MemberFailureKind;
  readonly requestId?: string | null;
  readonly retryable?: boolean;
  readonly fieldErrors?: readonly MemberFieldError[];
  readonly code?: string | null;
  readonly retryAt?: number | null;
  readonly currentRevision?: number | null;
}
