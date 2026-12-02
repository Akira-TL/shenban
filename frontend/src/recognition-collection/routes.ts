import { selectionPath } from "../child-context/selection.ts";
import { isObject, isUuid } from "../member-invitations/primitives.ts";

export function collectionChild(search: string): string | null {
  const ids = new URLSearchParams(search).getAll("childId");
  return ids.length === 1 && isUuid(ids[0]) ? ids[0].toLowerCase() : null;
}

export function recognitionCollectionPath(childId: string | null | undefined): string | null {
  if (!isUuid(childId)) return null;
  return "/recognition-collection?" + new URLSearchParams({ childId, source: "C01" });
}

export function showingPlan(childId: string | null): boolean {
  const state: unknown = history.state;
  return (
    childId !== null &&
    isObject(state) &&
    "collectionPlanFor" in state &&
    state.collectionPlanFor === childId
  );
}

export function pushPlan(childId: string): void {
  history.pushState({ collectionPlanFor: childId }, "");
}

function matchesExpression(url: string | null | undefined, childId: string): boolean {
  if (!url) return false;
  const previous = new URL(url);
  return (
    previous.origin === location.origin &&
    previous.pathname === "/" &&
    !previous.hash &&
    collectionChild(previous.search) === childId
  );
}

export function returnToExpression(childId: string | null, plan: boolean): void {
  const source = new URLSearchParams(location.search).getAll("source");
  if (childId && source.length === 1 && source[0] === "C01") {
    const steps = plan ? 2 : 1;
    const navigation = window.navigation;
    const current = navigation?.currentEntry;
    const fromExpression = current
      ? matchesExpression(navigation.entries()[current.index - steps]?.url, childId)
      : history.length > steps && matchesExpression(document.referrer, childId);
    if (fromExpression) {
      history.go(-steps);
      return;
    }
  }
  location.replace(childId ? selectionPath(childId) : "/");
}
