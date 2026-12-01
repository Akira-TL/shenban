import type {
  CreatedFamilyInvitation,
  FamilyInvitation,
  FamilyInvitationBinding,
  FamilyInvitationContextReply,
  CreateFamilyInvitationBody,
} from "./contracts.ts";

export const id = (value: number): string =>
  `00000000-0000-4000-8000-${String(value).padStart(12, "0")}`;
export const binding: FamilyInvitationBinding = {
  childId: id(1),
  familyId: id(2),
  guardianId: id(3),
  relationshipId: id(4),
  relationshipRevision: 1,
  dataOrigin: "synthetic",
  timezone: "Asia/Shanghai",
};
export const meta = {
  requestId: id(5),
  serverTime: "2026-12-01T08:00:00Z",
  revision: null,
  operationId: null,
  nextCursor: null,
  hasMore: false,
} as const;
export const context: FamilyInvitationContextReply = {
  data: {
    childId: binding.childId,
    familyId: binding.familyId,
    guardianId: binding.guardianId,
    relationshipId: binding.relationshipId,
    relationshipRevision: 1,
    dataOrigin: "synthetic",
    timezone: binding.timezone,
    available: true,
    policyVersion: "synthetic-family-v1",
    policyDigest: "a".repeat(64),
    validUntil: "2026-12-01T10:00:00Z",
    provisional: true,
    rules: [{ role: "co_guardian", actions: ["child.read"], maximumDurationSeconds: 3600 }],
    reason: null,
  },
  meta,
};
export const invitation: FamilyInvitation = {
  invitationId: id(6),
  childId: binding.childId,
  familyId: binding.familyId,
  inviterId: binding.guardianId,
  name: "本机受邀人",
  role: "co_guardian",
  scopes: ["child.read"],
  expiresAt: "2026-12-01T09:00:00Z",
  status: "invited",
  effectiveStatus: "invited",
  revision: 1,
  policyVersion: "synthetic-family-v1",
  policyDigest: "a".repeat(64),
  acceptedBy: null,
  relationshipId: null,
  createdAt: "2026-12-01T07:59:00Z",
  updatedAt: "2026-12-01T07:59:00Z",
  createdBy: binding.guardianId,
  dataOrigin: "synthetic",
};
export const created: CreatedFamilyInvitation = {
  ...invitation,
  acceptancePath: `/invitations/accept#invitationId=${invitation.invitationId}&token=${"t".repeat(43)}`,
  deliveryStatus: "not_sent",
};
export const body: CreateFamilyInvitationBody = {
  childId: binding.childId,
  inviteeContact: `local_research:${id(7)}`,
  name: invitation.name,
  role: "co_guardian",
  expiresAt: invitation.expiresAt,
  policyVersion: invitation.policyVersion,
  policyDigest: invitation.policyDigest,
};

export function reply(data: unknown, metadata: object = meta, status = 200): Response {
  return Response.json(
    { data, meta: metadata },
    { status, headers: { "X-Request-ID": meta.requestId } },
  );
}
