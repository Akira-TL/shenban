import { selectionPath } from "../child-context/selection.ts";
import { isObject, isUuid } from "../member-invitations/primitives.ts";

function queryId(search: string, key: string): string | null {
  const ids = new URLSearchParams(search).getAll(key);
  return ids.length === 1 && isUuid(ids[0]) ? ids[0].toLowerCase() : null;
}

export function collectionChild(search: string): string | null {
  return queryId(search, "childId");
}

export function captureSelection(search: string) {
  const collectionId = queryId(search, "collectionId");
  return collectionId ? { collectionId, itemId: queryId(search, "itemId") } : null;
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

export function pushCapture(childId: string, collectionId: string, itemId: string): void {
  const url = new URL(location.href);
  url.searchParams.set("collectionId", collectionId);
  url.searchParams.set("itemId", itemId);
  history.pushState({ collectionPlanFor: childId, captureFromPlan: true }, "", url);
}

export function setCaptureItem(itemId: string): void {
  const url = new URL(location.href);
  if (url.searchParams.get("itemId") === itemId) return;
  url.searchParams.set("itemId", itemId);
  history.replaceState(history.state, "", url);
}

export function returnToPlan(childId: string): boolean {
  if (history.state?.captureFromPlan === true) {
    history.back();
    return true;
  }
  const url = new URL(location.href);
  url.searchParams.delete("collectionId");
  url.searchParams.delete("itemId");
  history.replaceState({ collectionPlanFor: childId, directPlan: true }, "", url);
  return false;
}

export function returnToProfile(): boolean {
  if (history.state?.directPlan === true) {
    history.replaceState(null, "");
    return false;
  }
  history.back();
  return true;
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
    const steps = plan && history.state?.directPlan !== true ? 2 : 1;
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
