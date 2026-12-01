import type { ApiMeta, ApiResponse, DataOrigin } from "../member-invitations/contracts.ts";
import type { Member, MemberRole } from "../members/contracts.ts";

export type { ApiMeta, ApiResponse, Member, MemberRole };

export interface PatchMember {
  readonly expectedRevision: number;
  readonly role?: MemberRole;
  readonly resourceIds?: readonly string[];
  readonly actions?: readonly string[];
  readonly expiresAt?: string;
  readonly status?: "active" | "suspended";
}

export interface OrganizationChoice {
  readonly orgId: string;
  readonly name: string;
  readonly dataOrigin: DataOrigin;
  readonly membershipId: string;
  readonly membershipRevision: number;
  readonly expiresAt: string;
}

export interface RoleCount {
  readonly role: MemberRole;
  readonly count: number;
}

export interface MemberSummary {
  readonly orgId: string;
  readonly totalMemberCount: number;
  readonly effectiveMemberCount: number;
  readonly pendingInvitationCount: number;
  readonly roleCounts: readonly RoleCount[];
}

export interface MemberMutationOperation {
  readonly operationId: string;
  readonly orgId: string;
  readonly status: "completed";
  readonly result: Member;
}

export interface ReadMemberOptions {
  readonly orgId: string;
  readonly membershipId: string;
  readonly signal?: AbortSignal;
}

export interface PatchMemberOptions extends ReadMemberOptions {
  readonly body: PatchMember;
  readonly csrfToken: string;
  readonly idempotencyKey: string;
}

export interface ReadMemberOperationOptions {
  readonly orgId: string;
  readonly operationId: string;
  readonly signal?: AbortSignal;
}

export interface ReadMemberOrganizationsOptions {
  readonly cursor?: string;
  readonly limit?: number;
  readonly signal?: AbortSignal;
}

export interface ReadMemberSummaryOptions {
  readonly orgId: string;
  readonly signal?: AbortSignal;
}

export interface MemberReadMeta extends ApiMeta {
  readonly revision: number;
  readonly operationId: null;
  readonly nextCursor: null;
  readonly hasMore: false;
}

export interface MemberMutationMeta extends ApiMeta {
  readonly revision: number;
  readonly operationId: string;
  readonly nextCursor: null;
  readonly hasMore: false;
}

export type MemberOrganizationsMeta = ApiMeta & {
  readonly revision: null;
  readonly operationId: null;
} & (
    | { readonly nextCursor: string; readonly hasMore: true }
    | { readonly nextCursor: null; readonly hasMore: false }
  );

export interface MemberSummaryMeta extends ApiMeta {
  readonly revision: null;
  readonly operationId: null;
  readonly nextCursor: null;
  readonly hasMore: false;
}

export interface MemberResponse extends ApiResponse<Member> {
  readonly meta: MemberReadMeta;
}

export interface PatchedMemberResponse extends ApiResponse<Member> {
  readonly meta: MemberMutationMeta;
}

export interface MemberMutationOperationResponse extends ApiResponse<MemberMutationOperation> {
  readonly meta: MemberMutationMeta;
}

export interface MemberOrganizationsResponse extends ApiResponse<readonly OrganizationChoice[]> {
  readonly meta: MemberOrganizationsMeta;
}

export interface MemberSummaryResponse extends ApiResponse<MemberSummary> {
  readonly meta: MemberSummaryMeta;
}
