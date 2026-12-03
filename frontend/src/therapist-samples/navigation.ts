import { isUuid } from "../grants/api/primitives.ts";
import { SampleError } from "./api.ts";

export type Page = "analysis" | "annotations";
type Source = "workspace" | "children" | "assessments" | "assessment" | "samples" | "annotations";

const destinations: Record<Source, string> = {
  workspace: "/therapist",
  children: "/therapist/children",
  assessments: "/therapist/assessments",
  assessment: "/therapist/assessments/task",
  samples: "/therapist/samples",
  annotations: "/therapist/annotations",
};

export interface LocationState {
  readonly orgId: string | null;
  readonly childId: string | null;
  readonly sampleId: string | null;
  readonly assessmentId: string | null;
  readonly inferenceId: string | null;
  readonly from: Source | null;
  readonly submitted: boolean;
}

function optional(query: URLSearchParams, key: string): string | null {
  const existing = query.getAll(key);
  if (existing.length > 1) throw new SampleError("链接包含重复的资源标识。", 422);
  return existing[0] ?? null;
}

function identifier(query: URLSearchParams, key: string): string | null {
  const value = optional(query, key);
  if (value !== null && !isUuid(value)) throw new SampleError("链接中的资源标识无效。", 422);
  return value?.toLowerCase() ?? null;
}

function isSource(value: string | null): value is Source {
  return value !== null && Object.hasOwn(destinations, value);
}

export function readLocation(): LocationState {
  const query = new URLSearchParams(location.search);
  const from = optional(query, "from");
  return {
    orgId: identifier(query, "orgId"),
    childId: identifier(query, "childId"),
    sampleId: identifier(query, "sampleId"),
    assessmentId: identifier(query, "assessmentId"),
    inferenceId: identifier(query, "inferenceId"),
    from: isSource(from) ? from : null,
    submitted: optional(query, "filter") === "submitted",
  };
}

export function samplePath(page: Page, state: LocationState): string {
  const target = page === "analysis" ? destinations.samples : destinations.annotations;
  const query = new URLSearchParams();
  for (const key of [
    "orgId",
    "childId",
    "sampleId",
    "assessmentId",
    "inferenceId",
    "from",
  ] as const) {
    const value = state[key];
    if (value) query.set(key, value);
  }
  if (page === "annotations" && state.submitted) query.set("filter", "submitted");
  return query.size ? `${target}?${query}` : target;
}

export function sourcePath(state: LocationState): string {
  const fallback =
    state.from === "assessment" && !state.assessmentId
      ? "assessments"
      : (state.from ?? "workspace");
  if (fallback === "samples" || fallback === "annotations") {
    return samplePath(fallback === "samples" ? "analysis" : "annotations", {
      ...state,
      from: null,
      submitted: false,
    });
  }
  const query = new URLSearchParams();
  if (state.orgId) query.set("orgId", state.orgId);
  if (state.childId) query.set("childId", state.childId);
  if (fallback === "assessment" && state.assessmentId)
    query.set("assessmentId", state.assessmentId);
  return query.size ? `${destinations[fallback]}?${query}` : destinations[fallback];
}

export function inferredSource(page: Page): Source | null {
  if (!document.referrer) return null;
  const prior = new URL(document.referrer);
  if (prior.origin !== location.origin) return null;
  if (prior.pathname === destinations.samples && page === "annotations") return "samples";
  if (prior.pathname === destinations.annotations && page === "analysis") return "annotations";
  if (prior.pathname === destinations.assessment) return "assessment";
  if (prior.pathname === destinations.assessments) return "assessments";
  if (prior.pathname === destinations.children) return "children";
  return null;
}
