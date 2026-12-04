import type { IdentityResponse, Membership } from "../account/contracts.ts";
import { isUuid } from "../grants/api/primitives.ts";
import type { PlanMode } from "./contracts.ts";

export function parameter(
  key: "childId" | "orgId" | "planVersionId",
  search = location.search,
): string | null {
  const values = new URLSearchParams(search).getAll(key);
  return values.length === 1 && isUuid(values[0]) ? values[0].toLowerCase() : null;
}

export function workspacePath(
  path:
    | "/parent/training"
    | "/therapist/plans"
    | "/therapist"
    | "/therapist/children"
    | "/therapist/assessments"
    | "/therapist/samples"
    | "/therapist/annotations"
    | "/parent/me",
  childId: string | null = null,
  organizationId: string | null = null,
  versionId: string | null = null,
): string {
  const query = new URLSearchParams();
  if (childId) query.set("childId", childId);
  if (organizationId && path.startsWith("/therapist")) query.set("orgId", organizationId);
  if (versionId && (path === "/parent/training" || path === "/therapist/plans"))
    query.set("planVersionId", versionId);
  return query.size ? `${path}?${query}` : path;
}

export function currentOrganizations(session: IdentityResponse): readonly Membership[] {
  const now = Date.parse(session.meta.serverTime);
  if (session.data.roles.includes("child")) return [];
  return session.data.memberships.filter(
    (member) =>
      member.role === "therapist" &&
      member.status === "active" &&
      isUuid(member.orgId) &&
      Date.parse(member.expiresAt) > now,
  );
}

export function allowedRole(mode: PlanMode, session: IdentityResponse): boolean {
  return (
    !session.data.roles.includes("child") &&
    (mode === "guardian"
      ? session.data.roles.includes("guardian")
      : currentOrganizations(session).length > 0)
  );
}

export function sameSession(a: IdentityResponse, b: IdentityResponse): boolean {
  return (
    a.meta.sessionId === b.meta.sessionId &&
    a.data.userId === b.data.userId &&
    a.data.identityProvider === b.data.identityProvider &&
    a.data.identitySubject === b.data.identitySubject
  );
}

export function control<T extends HTMLElement>(id: string, type: new () => T): T {
  const result = document.getElementById(id);
  if (!(result instanceof type)) throw new Error(`训练工作区缺少控件 ${id}`);
  return result;
}

export function statusText(error: unknown): string {
  return error instanceof Error ? error.message : "暂时无法读取，请重试。";
}
