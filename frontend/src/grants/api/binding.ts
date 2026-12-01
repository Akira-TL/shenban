import type {
  GrantConfiguration,
  GrantRequest,
  GrantSubject,
  GrantTarget,
  GrantView,
  SaveGrant,
} from "./contracts.ts";
import { noLaterThan, sameId, sameInstant, sameSet } from "./primitives.ts";

export function subjectMatches(subject: GrantSubject, binding: GrantTarget): boolean {
  return (
    subject.subjectType === binding.subjectType &&
    sameId(subject.subjectId, binding.subjectId) &&
    (binding.orgId == null || sameId(subject.orgId, binding.orgId))
  );
}

export function grantMatches(grant: GrantView, binding: GrantTarget): boolean {
  return (
    sameId(grant.childId, binding.childId) &&
    subjectMatches(grant.subject, binding) &&
    (binding.orgId == null || sameId(grant.orgId, binding.orgId)) &&
    (binding.expectedGuardianId === undefined ||
      sameId(grant.guardianId, binding.expectedGuardianId))
  );
}

export function grantTime(grant: GrantView, serverTime: string): boolean {
  return noLaterThan(grant.updatedAt, serverTime);
}

export function pageMatches(
  grants: readonly GrantView[],
  options: GrantRequest,
  serverTime: string,
): boolean {
  return grants.every(
    (grant) =>
      sameId(grant.childId, options.childId) &&
      grantTime(grant, serverTime) &&
      (options.expectedGuardianId === undefined ||
        sameId(grant.guardianId, options.expectedGuardianId)),
  );
}

export function savedMatches(grant: GrantConfiguration, body: SaveGrant): boolean {
  return (
    sameSet(grant.scopes, body.scopes) &&
    sameSet(grant.purposes, body.purposes) &&
    sameId(grant.consentId, body.consentId) &&
    sameInstant(grant.expiresAt, body.expiresAt) &&
    (body.orgId == null || sameId(grant.orgId, body.orgId))
  );
}
