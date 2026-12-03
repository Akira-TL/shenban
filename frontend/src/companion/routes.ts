import { isUuid, sameId } from "../grants/api/primitives.ts";
import { collectionChild, recognitionCollectionPath } from "../recognition-collection/routes.ts";

export function companionPath(childId: string): string {
  return `/companion?${new URLSearchParams({ childId })}`;
}

export function companionCollectionPath(childId: string): string | null {
  const path = recognitionCollectionPath(childId);
  if (!path) return null;
  const url = new URL(path, location.origin);
  url.searchParams.set("source", "F01");
  return url.pathname + url.search;
}

export function companionVoicePath(childId: string): string {
  return `/personal-voice?${new URLSearchParams({ childId, source: "F01" })}`;
}

export function fromCompanion(search: string): boolean {
  const source = new URLSearchParams(search).getAll("source");
  return source.length === 1 && source[0] === "F01";
}

export function returnToCompanion(childId: string): void {
  const navigation = window.navigation;
  const current = navigation?.currentEntry;
  const previous = current ? navigation.entries()[current.index - 1]?.url : null;
  const target = previous ? new URL(previous) : null;
  if (
    target?.origin === location.origin &&
    target.pathname === "/companion" &&
    collectionChild(target.search) === childId.toLowerCase()
  ) {
    history.back();
    return;
  }
  location.replace(companionPath(childId));
}

export function matchesCompanionChild(search: string, childId: string): boolean {
  const query = new URLSearchParams(search);
  const ids = query.getAll("childId");
  return (
    !query.has("context") &&
    (ids.length === 0 || (ids.length === 1 && isUuid(ids[0]) && sameId(ids[0], childId)))
  );
}
