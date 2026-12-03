import { AccountError, restoreSession } from "../account/api.ts";
import type { IdentityResponse, Membership } from "../account/contracts.ts";
import { sameId } from "../grants/api/primitives.ts";
import { listChildren, PlanError } from "../plans/api.ts";
import type { ChildSummary } from "../plans/contracts.ts";
import { currentOrganizations, sameSession } from "../plans/navigation.ts";
import type { Scope } from "./contracts.ts";

const permission = "assessment.write";

export async function readIdentity(signal: AbortSignal): Promise<IdentityResponse> {
  signal.throwIfAborted();
  const identity = await restoreSession(AbortSignal.any([signal, AbortSignal.timeout(15000)]));
  signal.throwIfAborted();
  return identity;
}

export function assessmentOrganizations(identity: IdentityResponse): readonly Membership[] {
  if (
    identity.data.status !== "active" ||
    Date.parse(identity.meta.sessionExpiresAt) <= Date.parse(identity.meta.serverTime)
  )
    return [];
  return currentOrganizations(identity).filter((membership) =>
    membership.actions.includes(permission),
  );
}

export async function assessmentChildren(
  orgId: string,
  signal: AbortSignal,
): Promise<readonly ChildSummary[]> {
  signal.throwIfAborted();
  const children = await listChildren(orgId, signal);
  signal.throwIfAborted();
  return children.filter((child) => child.scopes?.includes(permission));
}

export async function verifyScope(
  scope: Scope,
  previous: IdentityResponse,
  signal: AbortSignal,
): Promise<string> {
  const identity = await readIdentity(signal);
  if (!sameSession(previous, identity)) {
    throw new PlanError("账号会话已更换，请重新核对机构和儿童。", 401);
  }
  if (!assessmentOrganizations(identity).some((member) => sameId(member.orgId, scope.orgId))) {
    throw new PlanError("当前账号在该机构的评估权限已失效。", 403);
  }
  const children = await assessmentChildren(scope.orgId, signal);
  if (!children.some((child) => sameId(child.childId, scope.childId))) {
    throw new PlanError("当前儿童的评估授权已失效。", 403);
  }
  return identity.meta.csrfToken;
}

export function accessLost(error: unknown): boolean {
  return (
    (error instanceof PlanError || error instanceof AccountError) &&
    [401, 403, 404].includes(error.status)
  );
}
