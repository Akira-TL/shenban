import type { ApiResponse } from "../../member-invitations/contracts.ts";
import type { Member } from "../../members/contracts.ts";

export interface AuditView {
  readonly auditId: string;
  readonly actorId: string;
  readonly orgId: string | null;
  readonly childId: string | null;
  readonly resourceType: string;
  readonly resourceId: string;
  readonly action: string;
  readonly diff: { readonly fields: readonly string[]; readonly revision: number };
  readonly purpose: string | null;
  readonly requestId: string;
  readonly serverTime: string;
  readonly result: string;
}

export interface MemberPermissions extends Pick<
  Member,
  "role" | "actions" | "expiresAt" | "status" | "revision"
> {
  readonly resourceIds: Member["resources"];
}

export interface PermissionChange {
  readonly operationId: string;
  readonly membershipId: string;
  readonly before: MemberPermissions;
  readonly after: MemberPermissions;
  readonly policyVersion: string | null;
  readonly suspensionEventId?: string;
}

export interface AuditDetail {
  readonly event: AuditView;
  readonly permissionChange: PermissionChange | null;
}

export interface ReadAuditDetailOptions {
  readonly orgId: string;
  readonly auditId: string;
  readonly signal?: AbortSignal;
}

export interface AuditScope {
  readonly orgId: string;
  readonly userId: string;
  readonly sessionId: string;
  readonly identityProvider: string;
  readonly identitySubject: string;
  readonly membershipId: string;
  readonly membershipRevision: number;
}

export type AuditDetailResponse = ApiResponse<AuditDetail>;

export type AuditDetailState =
  | { readonly phase: "loading"; readonly event: AuditView }
  | { readonly phase: "ready"; readonly event: AuditView; readonly reply: AuditDetailResponse }
  | {
      readonly phase: "error" | "denied";
      readonly event: AuditView;
      readonly message: string;
      readonly requestId: string | null;
    };
