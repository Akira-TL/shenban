import { selectionPath } from "../child-context/selection.ts";
import { isObject, isUuid } from "../member-invitations/primitives.ts";
import { recognitionProfilePath } from "../recognition-profile/routes.ts";

function queryId(search: string, key: string): string | null {
  const ids = new URLSearchParams(search).getAll(key);
  return ids.length === 1 && isUuid(ids[0]) ? ids[0].toLowerCase() : null;
}

export function collectionChild(search: string): string | null {
  return queryId(search, "childId");
}

export function captureSelection(search: string) {
  if (adaptationSelection(search)) return null;
  const collectionId = queryId(search, "collectionId");
  const views = new URLSearchParams(search).getAll("view");
  return collectionId
    ? {
        collectionId,
        itemId: queryId(search, "itemId"),
        samples: views.length === 1 && views[0] === "samples",
      }
    : null;
}

export function adaptationSelection(search: string) {
  const query = new URLSearchParams(search);
  const views = query.getAll("view");
  if (!views.includes("adaptation") && (views.length || !query.has("jobId"))) return null;
  const collectionId = queryId(search, "collectionId");
  const valid =
    views.length <= 1 &&
    !query.has("itemId") &&
    (!query.has("collectionId") || collectionId !== null);
  return { collectionId, jobId: valid ? queryId(search, "jobId") : null };
}

export function isCollectionProfileView(search: string): boolean {
  const query = new URLSearchParams(search);
  const views = query.getAll("view");
  return (
    views.length === 1 &&
    views[0] === "profile" &&
    !query.has("collectionId") &&
    !query.has("itemId") &&
    !query.has("jobId")
  );
}

export function collectionProfileUrl(): URL {
  const url = new URL(location.href);
  url.searchParams.set("view", "profile");
  url.searchParams.delete("collectionId");
  url.searchParams.delete("itemId");
  url.searchParams.delete("jobId");
  return url;
}

export function openCollectionProfile(childId: string): void {
  history.pushState({ collectionProfileFor: childId }, "", collectionProfileUrl());
}

export function profileFromAdaptation(childId: string | null): boolean {
  const state: unknown = history.state;
  return (
    childId !== null &&
    isCollectionProfileView(location.search) &&
    isObject(state) &&
    "collectionProfileFor" in state &&
    state.collectionProfileFor === childId
  );
}

export function recognitionCollectionPath(childId: string | null | undefined): string | null {
  if (!isUuid(childId)) return null;
  return "/recognition-collection?" + new URLSearchParams({ childId, source: "C01" });
}

export function parentCollectionPath(childId: string, samples = false): string {
  const query = new URLSearchParams({ childId, source: "H07" });
  if (samples) query.set("view", "samples");
  return "/recognition-collection?" + query;
}

export function fromRecognitionProfile(search: string): boolean {
  const source = new URLSearchParams(search).getAll("source");
  return source.length === 1 && source[0] === "H07";
}

export function needsParentDraft(search: string): boolean {
  const query = new URLSearchParams(search);
  return (
    fromRecognitionProfile(search) &&
    query.getAll("view").length === 1 &&
    query.get("view") === "samples" &&
    !query.has("collectionId") &&
    !query.has("itemId") &&
    !query.has("jobId")
  );
}

export function resolveParentReview(collectionId: string | null): void {
  const url = new URL(location.href);
  if (collectionId) url.searchParams.set("collectionId", collectionId);
  else url.searchParams.delete("view");
  history.replaceState(history.state, "", url);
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

export function collectionOrigin(
  childId: string,
): "profile" | "plan" | "capture" | "samples" | null {
  if (!showingPlan(childId)) return null;
  const origin: unknown = history.state.collectionFrom;
  if (origin === "profile" || origin === "plan" || origin === "capture" || origin === "samples")
    return origin;
  return history.state.captureFromPlan === true ? "plan" : null;
}

function distanceToPlan(childId: string): number {
  if (!showingPlan(childId)) return 0;
  const distance: unknown = history.state.collectionPlanDistance;
  if (typeof distance === "number" && Number.isSafeInteger(distance) && distance > 0)
    return distance;
  return history.state.captureFromPlan === true ? 1 : 0;
}

function pushCollectionView(
  childId: string,
  collectionId: string,
  view: "capture" | "samples",
  itemId: string | null,
  reviewRetake = false,
): void {
  const current = captureSelection(location.search);
  const fromPlan =
    showingPlan(childId) ||
    (fromRecognitionProfile(location.search) && !isCollectionProfileView(location.search));
  const origin = current
    ? current.samples
      ? "samples"
      : "capture"
    : fromPlan
      ? "plan"
      : "profile";
  const distance = distanceToPlan(childId);
  const collectionPlanDistance = current && !distance ? 0 : distance + 1;
  const url = new URL(location.href);
  url.searchParams.set("collectionId", collectionId);
  url.searchParams.delete("jobId");
  if (itemId) url.searchParams.set("itemId", itemId);
  else url.searchParams.delete("itemId");
  if (view === "samples") url.searchParams.set("view", view);
  else url.searchParams.delete("view");
  history.pushState(
    { collectionPlanFor: childId, collectionFrom: origin, collectionPlanDistance, reviewRetake },
    "",
    url,
  );
}

export function pushCapture(
  childId: string,
  collectionId: string,
  itemId: string | null,
  reviewRetake = false,
): void {
  pushCollectionView(childId, collectionId, "capture", itemId, reviewRetake);
}

export function pushSampleReview(childId: string, collectionId: string): void {
  pushCollectionView(childId, collectionId, "samples", null);
}

export function adaptationUrl(collectionId: string, jobId: string): URL {
  const url = new URL(location.href);
  url.searchParams.set("collectionId", collectionId);
  url.searchParams.set("view", "adaptation");
  url.searchParams.set("jobId", jobId);
  url.searchParams.delete("itemId");
  return url;
}

export function openAdaptation(
  childId: string,
  collectionId: string,
  jobId: string,
  replace: boolean,
): void {
  const url = adaptationUrl(collectionId, jobId);
  if (replace) {
    history.replaceState(history.state, "", url);
    return;
  }
  const distance = distanceToPlan(childId);
  history.pushState(
    {
      collectionPlanFor: childId,
      collectionFrom: "samples",
      collectionPlanDistance: distance ? distance + 1 : 0,
    },
    "",
    url,
  );
}

export function isSampleRetake(childId: string): boolean {
  return collectionOrigin(childId) === "samples" && history.state.reviewRetake === true;
}

export function setCaptureItem(itemId: string): void {
  const url = new URL(location.href);
  if (url.searchParams.get("itemId") === itemId) return;
  url.searchParams.set("itemId", itemId);
  history.replaceState(history.state, "", url);
}

export function returnToPlan(childId: string): boolean {
  const distance = distanceToPlan(childId);
  if (distance) {
    history.go(-distance);
    return true;
  }
  const url = new URL(location.href);
  url.searchParams.delete("collectionId");
  url.searchParams.delete("itemId");
  url.searchParams.delete("jobId");
  url.searchParams.delete("view");
  history.replaceState({ collectionPlanFor: childId, directPlan: true }, "", url);
  return false;
}

export function returnFromCollectionView(childId: string): boolean {
  if (!collectionOrigin(childId)) return returnToPlan(childId);
  history.back();
  return true;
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

export function returnToCollectionSource(childId: string | null, plan: boolean): void {
  if (fromRecognitionProfile(location.search)) {
    location.replace(childId ? recognitionProfilePath(childId) : "/children");
    return;
  }
  const source = new URLSearchParams(location.search).getAll("source");
  if (childId && source.length === 1 && source[0] === "C01") {
    const steps = plan && history.state?.directPlan !== true ? 2 + distanceToPlan(childId) : 1;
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
