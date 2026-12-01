import type { IdentityResponse } from "../contracts.ts";

export type MembershipItem = IdentityResponse["data"]["memberships"][number];

export function shareable(member: MembershipItem, serverTime: string): boolean {
  return (
    member.status === "active" &&
    Date.parse(member.expiresAt) > Date.parse(serverTime) &&
    member.resources.includes(member.orgId) &&
    ["admin", "therapist", "teacher", "collaborator"].includes(member.role)
  );
}

export function sameSharingIdentity(
  previous: IdentityResponse,
  current: IdentityResponse,
): boolean {
  return (
    previous.data.userId === current.data.userId &&
    previous.data.identityProvider === current.data.identityProvider &&
    previous.data.identitySubject === current.data.identitySubject &&
    previous.meta.sessionId === current.meta.sessionId
  );
}
