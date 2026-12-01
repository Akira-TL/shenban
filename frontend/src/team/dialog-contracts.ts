import type {
  CreatedMemberInvitation,
  MemberInvitation,
  MemberInvitationContext,
} from "../member-invitations/contracts.ts";
import type { Member, MemberRole } from "../members/contracts.ts";

export type TeamDraft = {
  name: string;
  contact: string;
  role: MemberRole;
  resourceIds: string[];
  actions: string[];
  expiresAt: string;
  reason: string;
};

export type TeamDialogState = {
  kind: "invite" | "edit" | "revoke" | "toggle" | "details";
  phase: "loading" | "ready" | "submitting" | "unknown" | "complete" | "error";
  orgId: string;
  orgName: string;
  member: Member | null;
  invitation: MemberInvitation | null;
  context: MemberInvitationContext | null;
  draft: TeamDraft;
  message: string | null;
  result: CreatedMemberInvitation | null;
};
