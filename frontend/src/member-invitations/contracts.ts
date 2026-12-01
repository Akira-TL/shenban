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

export type DataOrigin = "synthetic" | "real";
export type InvitationStatus = "invited" | "accepted" | "expired" | "revoked";
export type InvitationDeliveryStatus = "not_sent" | "delivered" | "unknown";

export interface CreateMemberInvitationBody {
  readonly inviteeContact: string;
  readonly name: string;
  readonly role: MemberRole;
  readonly resourceIds: readonly string[];
  readonly actions: readonly string[];
  readonly expiresAt: string;
}

export interface AssignmentRule {
  readonly role: MemberRole;
  readonly actions: readonly string[];
  readonly maximumDurationSeconds: number | null;
}

export interface MemberPolicy {
  readonly available: boolean;
  readonly orgId: string;
  readonly dataOrigin: DataOrigin;
  readonly policyVersion: string | null;
  readonly provisional: boolean;
  readonly approvalRef: string | null;
  readonly approvedAt: string | null;
  readonly invitationLifetimeSeconds: number | null;
  readonly rules: readonly AssignmentRule[];
  readonly reason: string | null;
}

export interface MemberInvitationContext {
  readonly orgId: string;
  readonly membershipId: string;
  readonly membershipRevision: number;
  readonly policy: MemberPolicy;
  readonly resourceIds: readonly string[];
}

export interface MemberInvitation {
  readonly invitationId: string;
  readonly inviterId: string;
  readonly inviteeIdentityHash: string;
  readonly targetType: "organization";
  readonly targetId: string;
  readonly name: string;
  readonly role: MemberRole;
  readonly scopes: readonly string[];
  readonly resourceIds: readonly string[];
  readonly expiresAt: string;
  readonly memberExpiresAt: string;
  readonly acceptedBy: string | null;
  readonly membershipId: string | null;
  readonly status: InvitationStatus;
  readonly revision: number;
  readonly policyVersion: string;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly dataOrigin: DataOrigin;
}

export type CreatedMemberInvitation = MemberInvitation &
  (
    | { readonly acceptancePath: string; readonly deliveryStatus: "not_sent" }
    | {
        readonly acceptancePath: null;
        readonly deliveryStatus: InvitationDeliveryStatus;
      }
  );

export interface MemberInvitationOperation {
  readonly operationId: string;
  readonly orgId: string;
  readonly status: "completed";
  readonly result: MemberInvitation;
}

export interface ApiMeta {
  readonly requestId: string;
  readonly serverTime: string;
  readonly revision: number | null;
  readonly nextCursor: string | null;
  readonly hasMore: boolean;
  readonly operationId: string | null;
}

export interface ApiResponse<T> {
  readonly data: T;
  readonly meta: ApiMeta;
}

export interface CreatedMemberInvitationResponse extends ApiResponse<CreatedMemberInvitation> {
  readonly meta: ApiMeta & { readonly operationId: string; readonly revision: number };
}

export interface MemberInvitationResponse extends ApiResponse<MemberInvitation> {
  readonly meta: ApiMeta & { readonly revision: number };
}

export type MemberInvitationFailureKind =
  "http" | "network" | "timeout" | "aborted" | "contract" | "input";

export type MemberInvitationErrorField =
  | "inviteeContact"
  | "name"
  | "role"
  | "resourceIds"
  | "actions"
  | "expiresAt"
  | "orgId"
  | "operationId"
  | "x-organization-id"
  | "request";

export interface MemberInvitationFieldError {
  readonly field: MemberInvitationErrorField;
  readonly code: string;
  readonly message: string;
}

export interface MemberInvitationErrorDetails {
  readonly code: string;
  readonly message: string;
  readonly fieldErrors: readonly MemberInvitationFieldError[];
  readonly retryable: boolean;
  readonly requestId: string;
  readonly currentRevision: number | null;
}
