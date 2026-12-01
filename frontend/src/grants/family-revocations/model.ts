import type { FamilyInvitation, FamilyInvitationBinding } from "../family-invitations/contracts.ts";
import type { FamilyMember } from "../family-members/contracts.ts";
import type { FamilyScope } from "../flow/state.ts";
import type { FamilyWorkspace } from "../flow/workspace.ts";
import type { ViewNotice } from "../view/contracts.ts";
import { noLaterThan, sameId, sameInstant, sameSet } from "../api/primitives.ts";
import { normalizedText } from "../../member-invitations/primitives.ts";

export type FamilyResource = FamilyMember | FamilyInvitation;
export type RevocationKind = "relationship" | "invitation";

export interface PendingRevocation {
  readonly kind: RevocationKind;
  readonly targetId: string;
  readonly operationId: string;
  readonly expectedRevision: number;
}

export type RevocationHost = Pick<
  FamilyWorkspace,
  | "scope"
  | "matches"
  | "state"
  | "session"
  | "timezone"
  | "now"
  | "observe"
  | "patch"
  | "revalidate"
  | "reject"
>;

export interface RevocationForm {
  readonly scope: FamilyScope;
  readonly childName: string;
  target: FamilyResource;
  reason: string;
  confirmed: boolean;
  mode: "edit" | "pending" | "blocked" | "retry";
  retryOperationId: string | null;
  notice: ViewNotice | null;
}

export function bindingFor(
  host: RevocationHost,
  scope: FamilyScope,
  signal?: AbortSignal,
): FamilyInvitationBinding | null {
  const child = host.state.selectedChild;
  if (!host.matches(scope) || !child || !sameId(scope.childId, child.childId)) return null;
  return {
    childId: scope.childId,
    familyId: child.ownerFamilyId,
    guardianId: scope.userId,
    relationshipId: scope.relationshipId,
    relationshipRevision: scope.relationshipRevision,
    timezone: host.timezone,
    dataOrigin: child.dataOrigin,
    signal,
  };
}

export function kindOf(target: FamilyResource): RevocationKind {
  return "invitationId" in target ? "invitation" : "relationship";
}

export function idOf(target: FamilyResource): string {
  return "invitationId" in target ? target.invitationId : target.relationshipId;
}

export function nameOf(target: FamilyResource): string {
  return "invitationId" in target ? target.name : target.displayName;
}

export function belongs(target: FamilyResource, binding: FamilyInvitationBinding): boolean {
  if (!sameId(target.childId, binding.childId) || target.dataOrigin !== binding.dataOrigin)
    return false;
  return "invitationId" in target
    ? sameId(target.inviterId, binding.guardianId) && sameId(target.familyId, binding.familyId)
    : target.role === "co_guardian" &&
        !sameId(target.guardianId, binding.guardianId) &&
        !sameId(target.relationshipId, binding.relationshipId);
}

export function eligible(target: FamilyResource, now: number): boolean {
  const date = new Date(now);
  if (!Number.isFinite(date.getTime())) return false;
  const current = date.toISOString();
  if (!noLaterThan(target.updatedAt, current)) return false;
  return "invitationId" in target
    ? target.status === "invited" && !noLaterThan(target.expiresAt, current)
    : target.role === "co_guardian" &&
        target.relationshipStatus === "verified" &&
        target.verifiedAt !== null &&
        noLaterThan(target.verifiedAt, current);
}

export function sameSubject(left: FamilyResource, right: FamilyResource): boolean {
  if (!sameId(left.createdBy, right.createdBy) || !sameInstant(left.createdAt, right.createdAt))
    return false;
  if ("invitationId" in left && "invitationId" in right) {
    return (
      sameId(left.invitationId, right.invitationId) &&
      left.name === right.name &&
      sameSet(left.scopes, right.scopes) &&
      sameInstant(left.expiresAt, right.expiresAt) &&
      left.policyVersion === right.policyVersion &&
      left.policyDigest === right.policyDigest
    );
  }
  return (
    "guardianId" in left &&
    "guardianId" in right &&
    sameId(left.relationshipId, right.relationshipId) &&
    sameId(left.guardianId, right.guardianId)
  );
}

export function revoked(target: FamilyResource): boolean {
  return "invitationId" in target
    ? target.status === "revoked" && !noLaterThan(target.expiresAt, target.updatedAt)
    : target.relationshipStatus === "revoked" &&
        target.verifiedAt !== null &&
        noLaterThan(target.verifiedAt, target.updatedAt);
}

export function validReason(value: string, kind: RevocationKind): boolean {
  const reason = normalizedText(value);
  return (
    reason.length > 0 &&
    [...reason].length <= 2000 &&
    (kind === "invitation" || !reason.includes("\u0000"))
  );
}

export function currentDescription(target: FamilyResource, serverTime: string): string {
  if ("invitationId" in target) {
    const labels = {
      invited: "待接受",
      blocked: "暂不可接受",
      accepted: "已接受",
      expired: "已过期",
      revoked: "已撤回",
    };
    return `现查「${target.name}」的邀请为${labels[target.effectiveStatus]}（版本 ${target.revision}）。`;
  }
  const status = { pending: "待验证", verified: "已验证", revoked: "已撤销" };
  const facts = [status[target.relationshipStatus]];
  if (
    target.relationshipStatus === "verified" &&
    (!target.verifiedAt || !noLaterThan(target.verifiedAt, serverTime))
  )
    facts.push("核验尚未生效");
  if (target.archivedAt !== null) facts.push("已归档");
  if (target.accountStatus === "suspended") facts.push("账号已停用");
  return `现查「${target.displayName}」的共同监护关系为${facts.join("、")}（版本 ${target.revision}）。`;
}
