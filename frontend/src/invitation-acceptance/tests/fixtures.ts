import type { IdentityResponse, Membership } from "../../account/contracts.ts";
import type { InvitationAccepted } from "../../member-invitations/contracts.ts";
import type { FamilyInvitationAccepted } from "../receipt.ts";

export const invitationId = "10000000-0000-4000-8000-000000000001";
export const operationId = "20000000-0000-4000-8000-000000000002";
export const userId = "30000000-0000-4000-8000-000000000003";
export const familyId = "40000000-0000-4000-8000-000000000004";
export const childId = "50000000-0000-4000-8000-000000000005";
export const relationshipId = "60000000-0000-4000-8000-000000000006";
export const requestId = "70000000-0000-4000-8000-000000000007";
export const binding = { invitationId, operationId, userId };
export const body = { token: "t".repeat(43), identityProofRef: "仅用于测试的核验引用" };
export const acceptedAt = "2026-12-01T14:00:00.123456Z";
export const meta = {
  operationId,
  requestId,
  revision: 2,
  serverTime: acceptedAt,
  hasMore: false,
  nextCursor: null,
} as const;
export const family: FamilyInvitationAccepted = {
  invitationId,
  operationId,
  targetType: "family",
  targetId: familyId,
  childId,
  familyId,
  relationshipId,
  acceptedBy: userId,
  status: "accepted",
  acceptedAt,
  invitationRevision: 2,
  relationshipRevision: 1,
  policyVersion: "合成测试政策",
  policyDigest: "f".repeat(64),
  scopes: ["child.read", "progress.read"],
  createdAt: acceptedAt,
  updatedAt: acceptedAt,
  createdBy: userId,
  dataOrigin: "synthetic",
};
export const organization: InvitationAccepted = {
  invitationId,
  operationId,
  targetType: "organization",
  targetId: "80000000-0000-4000-8000-000000000008",
  membershipId: "90000000-0000-4000-8000-000000000009",
  acceptedBy: userId,
  status: "accepted",
  acceptedAt,
  invitationRevision: 2,
  dataOrigin: "synthetic",
};

export const member: Membership = {
  membershipId: organization.membershipId,
  orgId: organization.targetId,
  userId,
  status: "active",
  role: "reviewer",
  expiresAt: "2026-12-02T14:00:00Z",
  resources: ["controlled-resource"],
  actions: [],
  revision: 1,
};

export const session: IdentityResponse = {
  data: {
    userId,
    identitySubject: userId,
    identityProvider: "local_research",
    displayName: "受邀测试账号",
    roles: ["guardian"],
    status: "active",
    verifiedAt: acceptedAt,
    memberships: [],
    guardianChildIds: [childId],
    capabilities: [],
  },
  meta: {
    requestId,
    serverTime: acceptedAt,
    sessionId: operationId,
    csrfToken: "test-csrf",
    sessionExpiresAt: "2026-12-07T14:00:00Z",
  },
};

export function rejection(status: number, code: string): Response {
  return Response.json(
    {
      error: {
        code,
        message: "合成拒绝",
        requestId,
        retryable: false,
        fieldErrors: [],
        currentRevision: null,
      },
    },
    { status },
  );
}
