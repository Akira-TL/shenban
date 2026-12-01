import type { MemberInvitation } from "../member-invitations/contracts.ts";
import type { Member } from "../members/contracts.ts";

export interface TeamViewState {
  phase: "loading" | "ready" | "error" | "signedOut";
  actor: { userId: string; displayName: string; localTesting: boolean } | null;
  organizations: readonly { orgId: string; name: string }[];
  selectedOrgId: string | null;
  moreOrganizations: boolean;
  permissions: { invite: boolean; update: boolean; audit: boolean };
  summary: {
    totalMemberCount: number;
    effectiveMemberCount: number;
    pendingInvitationCount: number;
    roleCounts: readonly { role: string; count: number }[];
  } | null;
  tab: "members" | "invitations";
  members: readonly Member[];
  invitations: readonly MemberInvitation[];
  filters: { q: string; role: string; status: string };
  paging: { page: number; previous: boolean; next: boolean };
  busy: boolean;
  notice: { kind: "info" | "error" | "success"; message: string } | null;
}
