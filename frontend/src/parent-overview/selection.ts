import { isUuid } from "../grants/api/primitives.ts";
import type { ChildChoice } from "../recognition-profile/access.ts";

const selectionKey = "shenban.parent-overview.selection";

export function requestedChild(search: string): string | null | undefined {
  const values = new URLSearchParams(search).getAll("childId");
  if (values.length === 0) return null;
  return values.length === 1 && isUuid(values[0]) ? values[0].toLowerCase() : undefined;
}

export function childPath(path: string, childId: string | null): string {
  return childId ? `${path}?${new URLSearchParams({ childId })}` : path;
}

function rememberedChild(sessionId: string): string | null {
  try {
    const saved = sessionStorage.getItem(selectionKey);
    const scope = `${sessionId}/`;
    const childId = saved?.startsWith(scope) ? saved.slice(scope.length) : null;
    return isUuid(childId) ? childId.toLowerCase() : null;
  } catch {
    return null;
  }
}

export function selectVisibleChild(
  children: readonly ChildChoice[],
  requested: string | null | undefined,
  sessionId: string,
): ChildChoice | undefined {
  if (requested !== null) return children.find((child) => child.childId === requested);
  const preferred = rememberedChild(sessionId);
  return children.find((child) => child.childId === preferred) ?? children[0];
}

export function rememberChild(sessionId: string, childId: string): void {
  try {
    sessionStorage.setItem(selectionKey, `${sessionId}/${childId}`);
  } catch {
    return;
  }
}

export function forgetChild(sessionId: string, childId: string): void {
  if (rememberedChild(sessionId) !== childId) return;
  try {
    sessionStorage.removeItem(selectionKey);
  } catch {
    return;
  }
}
