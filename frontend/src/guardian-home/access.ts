import { AccountError, restoreSession } from "../account/api.ts";
import type { IdentityResponse } from "../account/contracts.ts";
import { GrantError } from "../grants/api/errors.ts";
import { readGrantManagementContext } from "../grants/api/management.ts";
import { isUuid, sameId } from "../grants/api/primitives.ts";
import { childChoices, sessionLifetime, type ChildChoice } from "../recognition-profile/access.ts";

export interface GuardianHome {
  readonly children: readonly ChildChoice[];
  readonly selected: ChildChoice | null;
  readonly canManage: boolean;
  readonly expiresIn: number;
  readonly csrfToken: string;
}

function requireGuardian(session: IdentityResponse): void {
  if (session.data.status !== "active" || !(sessionLifetime(session.meta) > 0))
    throw new AccountError("账号会话已失效，请重新登录。", 401);
  if (!session.data.roles.includes("guardian"))
    throw new AccountError("请使用监护人账号进入家庭管理。", 403);
}

async function canManage(
  context: ChildChoice | null,
  guardianId: string,
  signal: AbortSignal,
): Promise<boolean> {
  if (!context) return false;
  try {
    await readGrantManagementContext(context.childId, guardianId, signal);
    return true;
  } catch (error) {
    if (error instanceof GrantError && [403, 404].includes(error.status)) return false;
    throw error;
  }
}

export async function readGuardianHome(
  requestedChild: string | null,
  signal: AbortSignal,
): Promise<GuardianHome> {
  const started = await restoreSession(signal);
  requireGuardian(started);
  const listed = await childChoices(started.data.guardianChildIds, signal);
  const requested = isUuid(requestedChild)
    ? (listed.find((child) => sameId(child.childId, requestedChild)) ?? null)
    : null;
  const manage = await canManage(requested, started.data.userId, signal);
  const current = await restoreSession(signal);
  signal.throwIfAborted();
  requireGuardian(current);
  if (
    !sameId(current.data.userId, started.data.userId) ||
    !sameId(current.meta.sessionId, started.meta.sessionId)
  )
    throw new AccountError("当前账号已变化，请重新核对孩子资料。", 401);
  const active = new Set(current.data.guardianChildIds.map((id) => id.toLowerCase()));
  const children = listed.filter((child) => active.has(child.childId));
  const selected = requested && active.has(requested.childId) ? requested : null;
  return {
    children,
    selected,
    canManage: selected !== null && manage,
    expiresIn: sessionLifetime(current.meta),
    csrfToken: current.meta.csrfToken,
  };
}
