import type { GrantPageMeta, GrantReply } from "../api/contracts.ts";

export interface FamilyMember {
  readonly relationshipId: string;
  readonly childId: string;
  readonly guardianId: string;
  readonly displayName: string;
  readonly accountStatus: "active" | "suspended";
  readonly role: "primary" | "co_guardian";
  readonly relationshipStatus: "pending" | "verified" | "revoked";
  readonly verifiedAt: string | null;
  readonly archivedAt: string | null;
  readonly revision: number;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly createdBy: string;
  readonly dataOrigin: "synthetic" | "real";
}

export interface FamilyMembersQuery {
  readonly childId: string;
  readonly primaryGuardianId: string;
  readonly relationshipId: string;
  readonly relationshipRevision: number;
  readonly dataOrigin: "synthetic" | "real";
  readonly includeHistory?: boolean;
  readonly limit?: number;
  readonly cursor?: string;
  readonly signal?: AbortSignal;
}

export type FamilyMembersReply = GrantReply<readonly FamilyMember[], GrantPageMeta>;
