import { readChildMode, WorkspaceError } from "../child-workspace/session.ts";
import { fetchChild } from "./contracts.ts";
import type { ChildContextState } from "./contracts.ts";

export interface ResolvedExpressionContext {
  state: ChildContextState;
  boundChildId: string | null;
  remainingMs: number | null;
  sessionId?: string;
}

export async function resolveExpressionContext(
  childId: string | undefined,
  signal: AbortSignal,
): Promise<ResolvedExpressionContext> {
  let mode;
  try {
    mode = await readChildMode(signal);
  } catch (error: unknown) {
    if (error instanceof WorkspaceError && error.status === 401 && !childId)
      return { state: { kind: "research" }, boundChildId: null, remainingMs: null };
    throw error;
  }
  const remainingMs = Date.parse(mode.meta.sessionExpiresAt) - Date.parse(mode.meta.serverTime);
  if (mode.data) {
    if (childId && childId.toLowerCase() !== mode.data.childId.toLowerCase())
      throw new WorkspaceError("当前儿童模式只能打开监护人已选择的孩子。", 403);
    return {
      state: { kind: "ready", child: mode.data },
      boundChildId: mode.data.childId,
      remainingMs,
      sessionId: mode.meta.sessionId,
    };
  }
  if (!childId) return { state: { kind: "empty" }, boundChildId: null, remainingMs };
  return {
    state: { kind: "ready", child: await fetchChild(childId, signal) },
    boundChildId: null,
    remainingMs,
    sessionId: mode.meta.sessionId,
  };
}
