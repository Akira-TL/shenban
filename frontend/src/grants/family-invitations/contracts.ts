import type { ApiMeta } from "../../member-invitations/contracts.ts";
import type {
  EmptyGrantMeta,
  GrantPageMeta,
  GrantReadMeta,
  GrantReply,
  GrantWriteMeta,
} from "../api/contracts.ts";

export type InvitationStatus = "invited" | "accepted" | "expired" | "revoked";

export interface FamilyInvitation {
  readonly invitationId: string;
  readonly childId: string;
  readonly familyId: string;
  readonly inviterId: string;
  readonly name: string;
  readonly role: "co_guardian";
  readonly scopes: readonly string[];
  readonly expiresAt: string;
  readonly status: InvitationStatus;
  readonly effectiveStatus: InvitationStatus | "blocked";
  readonly revision: number;
  readonly policyVersion: string;
  readonly policyDigest: string;
  readonly acceptedBy: string | null;
  readonly relationshipId: string | null;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly createdBy: string;
  readonly dataOrigin: "synthetic" | "real";
}

export interface CreatedFamilyInvitation extends FamilyInvitation {
  readonly acceptancePath: string | null;
  readonly deliveryStatus: "not_sent";
}

export interface FamilyInvitationRule {
  readonly role: "co_guardian";
  readonly actions: readonly string[];
  readonly maximumDurationSeconds: number;
}

export interface FamilyInvitationContext {
  readonly childId: string;
  readonly familyId: string;
  readonly guardianId: string;
  readonly relationshipId: string;
  readonly relationshipRevision: number;
  readonly timezone: string | null;
  readonly dataOrigin: "synthetic" | "real";
  readonly available: boolean;
  readonly policyVersion: string | null;
  readonly policyDigest: string | null;
  readonly validUntil: string | null;
  readonly provisional: boolean | null;
  readonly rules: readonly FamilyInvitationRule[];
  readonly reason: string | null;
}

export interface CreateFamilyInvitationBody {
  readonly childId: string;
  readonly inviteeContact: string;
  readonly name: string;
  readonly role: "co_guardian";
  readonly expiresAt: string;
  readonly policyVersion: string;
  readonly policyDigest: string;
}

export interface FamilyInvitationOperation {
  readonly operationId: string;
  readonly childId: string;
  readonly status: "completed";
  readonly result: FamilyInvitation;
}

export interface FamilyInvitationBinding {
  readonly childId: string;
  readonly familyId: string;
  readonly guardianId: string;
  readonly relationshipId: string;
  readonly relationshipRevision: number;
  readonly timezone: string;
  readonly dataOrigin: "synthetic" | "real";
  readonly signal?: AbortSignal;
}

export interface FamilyInvitationPageQuery extends FamilyInvitationBinding {
  readonly q?: string;
  readonly role?: "co_guardian";
  readonly status?: InvitationStatus;
  readonly limit?: number;
  readonly cursor?: string;
}

export interface FamilyInvitationReadQuery extends FamilyInvitationBinding {
  readonly invitationId: string;
  readonly minimumRevision?: number;
}

export interface FamilyInvitationOperationQuery extends FamilyInvitationBinding {
  readonly operationId: string;
}

export interface FamilyInvitationCreateQuery extends FamilyInvitationBinding {
  readonly body: CreateFamilyInvitationBody;
  readonly context: FamilyInvitationContextReply;
  readonly idempotencyKey: string;
  readonly csrfToken: string;
}

export type FamilyInvitationReply<M extends ApiMeta = ApiMeta> = GrantReply<FamilyInvitation, M>;
export type FamilyInvitationContextReply = GrantReply<FamilyInvitationContext, EmptyGrantMeta>;
export type FamilyInvitationPageReply = GrantReply<readonly FamilyInvitation[], GrantPageMeta>;
export type FamilyInvitationReadReply = FamilyInvitationReply<GrantReadMeta>;
export type FamilyInvitationOperationReply = GrantReply<FamilyInvitationOperation, GrantWriteMeta>;
export type FamilyInvitationCreateReply = GrantReply<CreatedFamilyInvitation, GrantWriteMeta>;
