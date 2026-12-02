import { AccountError, restoreSession } from "../account/api.ts";
import type { SessionMetadata } from "../account/contracts.ts";
import { ChildrenError, listChildren } from "../children/api.ts";
import { isUuid, sameId } from "../grants/api/primitives.ts";
import { ProfileError } from "./api.ts";

export interface ChildChoice {
  readonly childId: string;
  readonly nickname: string;
}

export function sessionLifetime(meta: SessionMetadata): number {
  return Date.parse(meta.sessionExpiresAt) - Date.parse(meta.serverTime);
}

export async function guardianSession(signal: AbortSignal, childId: string, sessionId?: string) {
  const session = await restoreSession(AbortSignal.any([signal, AbortSignal.timeout(15_000)]));
  signal.throwIfAborted();
  const { data, meta } = session;
  if (
    data.status !== "active" ||
    !isUuid(meta.sessionId) ||
    !(sessionLifetime(meta) > 0) ||
    (sessionId && !sameId(sessionId, meta.sessionId))
  )
    throw new ProfileError("会话已变化，请重新登录后核对儿童。", 401);
  if (!data.roles.includes("guardian"))
    throw new ProfileError("请使用有权管理儿童的监护人账号。", 403);
  if (!data.guardianChildIds.some((id) => sameId(id, childId)))
    throw new ProfileError("当前账号没有所选儿童的有效监护权限。", 403);
  return session;
}

export async function childChoices(
  authorizedIds: readonly string[],
  signal: AbortSignal,
): Promise<readonly ChildChoice[]> {
  const ids = new Set(authorizedIds.map((id) => id.toLowerCase()));
  const children = new Map<string, ChildChoice>();
  const cursors = new Set<string>();
  let cursor: string | null = null;
  do {
    const page = await listChildren("", cursor, signal);
    signal.throwIfAborted();
    for (const child of page.data) {
      const childId = child.childId.toLowerCase();
      if (child.status === "active" && isUuid(childId) && ids.has(childId))
        children.set(childId, { childId, nickname: child.nickname });
    }
    cursor = page.meta.nextCursor;
    if (cursor) {
      if (cursors.has(cursor)) throw new ProfileError("儿童列表无法核对，请重新读取。");
      cursors.add(cursor);
    }
  } while (cursor && children.size < ids.size);
  return Array.from(children.values());
}

export function problem(error: unknown): ProfileError {
  if (error instanceof ProfileError) return error;
  if (error instanceof AccountError || error instanceof ChildrenError) {
    if (error.status === 401) return new ProfileError("会话已失效，请重新登录。", 401);
    if ([403, 404].includes(error.status))
      return new ProfileError("当前账号无法读取所选儿童的档案。", error.status);
    return new ProfileError("暂时无法核对儿童与会话，请检查网络后重试。", error.status);
  }
  return new ProfileError("暂时无法核对档案状态，请重新读取。");
}
