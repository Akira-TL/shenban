import { isUuid } from "../children/contracts.ts";
import { readTaskEntry } from "../collaboration/tasks/routes.ts";

function isCalendarDate(value: string | null): value is string {
  if (!value || !/^(?!0000)\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const parsed = new Date(`${value}T00:00:00Z`);
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
}

function parentPeriodReturn(
  value: string,
  page: "/parent/trends" | "/parent/analysis",
): string | null {
  const origin = "https://return.invalid";
  const url = new URL(value, origin);
  if (url.origin !== origin || url.pathname !== page || value !== url.pathname + url.search)
    return null;
  const keys = [...url.searchParams.keys()];
  if (
    new Set(keys).size !== keys.length ||
    keys.some((key) => !["childId", "start", "end"].includes(key))
  ) {
    return null;
  }
  const child = url.searchParams.get("childId");
  if (child !== null && !isUuid(child)) return null;
  const start = url.searchParams.get("start");
  const end = url.searchParams.get("end");
  if (start === null && end === null) return value;
  return isCalendarDate(start) && isCalendarDate(end) && start <= end ? value : null;
}

function guardianHomeReturn(value: string): string | null {
  const origin = "https://return.invalid";
  const url = new URL(value, origin);
  if (url.origin !== origin || url.pathname !== "/parent/me" || value !== url.pathname + url.search)
    return null;
  const keys = [...url.searchParams.keys()];
  if (
    keys.length &&
    (keys.length !== 1 || keys[0] !== "childId" || !isUuid(url.searchParams.get("childId")))
  )
    return null;
  return value;
}

function reportsReturn(value: string): string | null {
  const origin = "https://return.invalid";
  const url = new URL(value, origin);
  if (
    url.origin !== origin ||
    url.pathname !== "/parent/reports" ||
    value !== url.pathname + url.search
  )
    return null;
  const keys = [...url.searchParams.keys()];
  if (
    new Set(keys).size !== keys.length ||
    keys.some((key) => !["childId", "week", "reportVersionId"].includes(key))
  )
    return null;
  const child = url.searchParams.get("childId");
  const week = url.searchParams.get("week");
  const version = url.searchParams.get("reportVersionId");
  if (child !== null && !isUuid(child)) return null;
  if (version !== null && (!child || !isUuid(version))) return null;
  return week === null || week === "current" || week === "previous" ? value : null;
}

function familyReturn(value: string): string | null {
  const origin = "https://return.invalid";
  const url = new URL(value, origin);
  if (
    url.origin !== origin ||
    url.pathname !== "/family" ||
    url.hash ||
    value !== url.pathname + url.search
  )
    return null;
  const keys = [...url.searchParams.keys()];
  if (
    new Set(keys).size !== keys.length ||
    keys.some((key) => !["childId", "subjectType", "subjectId", "orgId"].includes(key))
  )
    return null;
  const child = url.searchParams.get("childId");
  if (child !== null && !isUuid(child)) return null;
  const subject = url.searchParams.get("subjectId");
  const type = url.searchParams.get("subjectType");
  const organization = url.searchParams.get("orgId");
  if (subject !== null || type !== null || organization !== null) {
    if (
      !isUuid(subject) ||
      (type !== "person" && type !== "organization") ||
      (organization !== null && !isUuid(organization)) ||
      (type === "person" && organization === null) ||
      (type === "organization" &&
        organization !== null &&
        organization.toLowerCase() !== subject.toLowerCase())
    )
      return null;
  }
  return value;
}

function trainingReturn(value: string): string | null {
  const origin = "https://return.invalid";
  const url = new URL(value, origin);
  const guardian = url.pathname === "/parent/training";
  const assessment = url.pathname === "/therapist/assessments/task";
  const report = url.pathname === "/therapist/reports";
  const therapist =
    assessment ||
    report ||
    ["/therapist", "/therapist/children", "/therapist/plans", "/therapist/assessments"].includes(
      url.pathname,
    );
  if (url.origin !== origin || value !== url.pathname + url.search || (!guardian && !therapist))
    return null;
  const allowed = guardian ? ["childId", "planVersionId"] : ["childId", "orgId"];
  if (url.pathname === "/therapist/plans") allowed.push("planVersionId");
  if (assessment) allowed.push("assessmentId");
  if (report) allowed.push("reportId", "reportVersionId");
  const keys = [...url.searchParams.keys()];
  if (
    new Set(keys).size !== keys.length ||
    keys.some((key) => !allowed.includes(key) || !isUuid(url.searchParams.get(key)))
  ) {
    return null;
  }
  if (url.searchParams.has("planVersionId") && !url.searchParams.has("childId")) return null;
  if (assessment && keys.length !== allowed.length) return null;
  if (report) {
    const draft = url.searchParams.has("reportId");
    const version = url.searchParams.has("reportVersionId");
    if (
      (draft && version) ||
      ((draft || version) && (!keys.includes("childId") || !keys.includes("orgId")))
    )
      return null;
  }
  return value;
}

function sampleReturn(value: string): string | null {
  const origin = "https://return.invalid";
  const url = new URL(value, origin);
  const annotations = url.pathname === "/therapist/annotations";
  if (
    url.origin !== origin ||
    value !== url.pathname + url.search ||
    (!annotations && url.pathname !== "/therapist/samples")
  )
    return null;
  const ids = ["orgId", "childId", "sampleId", "assessmentId", "inferenceId"];
  const sources = ["workspace", "children", "assessments", "assessment", "samples", "annotations"];
  const keys = [...url.searchParams.keys()];
  if (new Set(keys).size !== keys.length) return null;
  for (const key of keys) {
    const param = url.searchParams.get(key);
    if (ids.includes(key) && isUuid(param)) continue;
    if (key === "from" && param && sources.includes(param)) continue;
    if (key === "filter" && annotations && param === "submitted") continue;
    return null;
  }
  if (
    ["sampleId", "assessmentId", "inferenceId"].some((key) => keys.includes(key)) &&
    (!keys.includes("orgId") || !keys.includes("childId"))
  )
    return null;
  return value;
}

function collaborationReturn(value: string): string | null {
  const origin = "https://return.invalid";
  const url = new URL(value, origin);
  const children = url.pathname === "/collaboration/children";
  const trends = url.pathname === "/collaboration/trends";
  const batches = url.pathname === "/collaboration/batches";
  const tasks = url.pathname === "/collaboration/tasks";
  const notifications = url.pathname === "/collaboration/notifications";
  if (
    url.origin !== origin ||
    value !== url.pathname + url.search ||
    (!children &&
      !trends &&
      !batches &&
      !tasks &&
      !notifications &&
      url.pathname !== "/collaboration")
  )
    return null;
  const keys = [...url.searchParams.keys()];
  if (notifications) {
    const from = url.searchParams.get("from");
    return !keys.length ||
      (isUuid(url.searchParams.get("orgId")) &&
        ((from === null && keys.length === 1) || (from === "therapist" && keys.length === 2)))
      ? value
      : null;
  }
  const start = url.searchParams.get("start");
  const end = url.searchParams.get("end");
  if (start !== null || end !== null) {
    if (!isCalendarDate(start) || !isCalendarDate(end) || start > end) return null;
  }
  if (tasks) {
    try {
      readTaskEntry(url.search);
      return value;
    } catch {
      return null;
    }
  }
  const identifiers = children ? ["orgId", "groupId", "childId"] : ["orgId", "groupId"];
  if (batches) identifiers.push("childId", "batchId");
  const options = trends ? ["start", "end", "view"] : ["start", "end"];
  if (
    new Set(keys).size !== keys.length ||
    keys.some((key) => ![...identifiers, ...options].includes(key))
  )
    return null;
  for (const key of identifiers) {
    if (url.searchParams.has(key) && !isUuid(url.searchParams.get(key))) return null;
  }
  const view = url.searchParams.get("view");
  if (view !== null && !["4w", "3m", "compare"].includes(view)) return null;
  if (
    ["groupId", "childId", "batchId"].some((key) => keys.includes(key)) &&
    !keys.includes("orgId")
  )
    return null;
  return value;
}

function operationsReturn(value: string): string | null {
  const origin = "https://return.invalid";
  const url = new URL(value, origin);
  const training = url.pathname === "/ops/training";
  const datasets = url.pathname === "/ops/datasets";
  const releases = url.pathname === "/ops/releases";
  const organizationPages = [
    "/ops",
    "/ops/model-versions",
    "/ops/monitoring",
    "/ops/logs",
    "/ops/members",
  ].includes(url.pathname);
  if (
    url.origin !== origin ||
    value !== url.pathname + url.search ||
    (!training && !datasets && !organizationPages && !releases)
  )
    return null;
  const keys = [...url.searchParams.keys()];
  const permitted = training
    ? ["projectId", "datasetVersionId", "runId"]
    : datasets
      ? ["projectId"]
      : releases
        ? ["orgId", "modelVersionId", "releaseId"]
        : ["orgId"];
  if (
    new Set(keys).size !== keys.length ||
    keys.some((key) => !permitted.includes(key) || !isUuid(url.searchParams.get(key))) ||
    (training && keys.some((key) => key !== "projectId" && !keys.includes("projectId")))
  )
    return null;
  return value;
}

export function onboardingReturnPath(search: string): string | null {
  const parameters = new URLSearchParams(search);
  if (parameters.getAll("next").length !== 1) {
    return null;
  }
  const destination = parameters.get("next");
  const parentChild = "/parent?childId=";
  if (
    destination === "/parent" ||
    (destination?.startsWith(parentChild) && isUuid(destination.slice(parentChild.length)))
  ) {
    return parameters.size === 1 ? destination : null;
  }
  if (destination === "/parent/me" || destination?.startsWith("/parent/me?"))
    return [...parameters.keys()].length === 1 ? guardianHomeReturn(destination) : null;
  if (destination?.startsWith("/parent/trends"))
    return parameters.size === 1 ? parentPeriodReturn(destination, "/parent/trends") : null;
  if (destination?.startsWith("/parent/analysis"))
    return parameters.size === 1 ? parentPeriodReturn(destination, "/parent/analysis") : null;
  if (destination?.startsWith("/parent/reports"))
    return parameters.size === 1 ? reportsReturn(destination) : null;
  if (destination?.startsWith("/family"))
    return [...parameters.keys()].length === 1 ? familyReturn(destination) : null;
  if (destination?.startsWith("/collaboration"))
    return parameters.size === 1 ? collaborationReturn(destination) : null;
  if (destination === "/ops" || destination?.startsWith("/ops/"))
    return parameters.size === 1 ? operationsReturn(destination) : null;
  if (
    destination?.startsWith("/therapist/samples") ||
    destination?.startsWith("/therapist/annotations")
  )
    return parameters.size === 1 ? sampleReturn(destination) : null;
  if (destination?.startsWith("/parent/training") || destination?.startsWith("/therapist"))
    return [...parameters.keys()].length === 1 ? trainingReturn(destination) : null;
  if (
    destination === "/children" ||
    destination === "/team" ||
    destination === "/training" ||
    destination === "/atom-lab" ||
    destination === "/parent/messages" ||
    destination === "/invitations/accept"
  ) {
    return [...parameters.keys()].length === 1 ? destination : null;
  }
  if (parameters.get("next") !== "/onboarding") return null;
  if ([...parameters.keys()].some((key) => !["next", "role", "returnTo"].includes(key)))
    return null;
  const target = new URLSearchParams();
  if (parameters.has("role")) {
    if (parameters.getAll("role").length !== 1) return null;
    const role = parameters.get("role");
    if (role !== "child" && role !== "guardian" && role !== "therapist") return null;
    target.set("role", role);
  }
  if (parameters.has("returnTo")) {
    if (parameters.getAll("returnTo").length !== 1 || parameters.get("returnTo") !== "children")
      return null;
    target.set("returnTo", "children");
  }
  return `/onboarding${target.size ? `?${target}` : ""}`;
}
