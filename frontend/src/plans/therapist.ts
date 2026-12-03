import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/duotone/style.css";
import "@phosphor-icons/web/bold/style.css";
import "./style.css";
import "./therapist.css";
import { restoreSession } from "../account/api.ts";
import { readArchive, staffOrganizations } from "../collaboration/children/api.ts";
import { archiveSource, childrenPath } from "../collaboration/children/routes.ts";
import { canOpenInbox } from "../collaboration/notifications/api.ts";
import { readContext as readCollaborationContext } from "../collaboration/tasks/api.ts";
import { tasksPath } from "../collaboration/tasks/routes.ts";
import { therapistReportsPath } from "../therapist-assessments/report-link.ts";
import { showCapabilityTrends } from "./therapist/capability-trends.ts";
import { showChildTrainingSummary } from "./therapist/child-training-summary.ts";
import { showRecognitionProfile } from "./therapist/profile.ts";
import { clearTrainingHistory, showTrainingHistory } from "./therapist/training-history.ts";
import { clearWorkspaceMetrics, showWorkspaceMetrics } from "./therapist/workspace-metrics.ts";
import { PlanError, childDetail, childPage, listChildren } from "./api.ts";
import type { ChildSummary } from "./contracts.ts";
import {
  control,
  currentOrganizations,
  parameter,
  statusText,
  workspacePath,
} from "./navigation.ts";

const directory = location.pathname === "/therapist/children";
const source = directory ? archiveSource() : null;
const path = directory ? "/therapist/children" : "/therapist";
const title = directory ? "儿童档案管理" : "康复师工作台";
const page = control("therapist-main", HTMLElement);
const scope = control("therapist-scope", HTMLElement);
const org = control("therapist-org", HTMLSelectElement);
const list = control("therapist-list", HTMLElement);
const search = control("therapist-search", HTMLInputElement);
const notice = control("therapist-notice", HTMLElement);
const retry = control("therapist-retry", HTMLButtonElement);
const details = control("therapist-detail", HTMLElement);
const message = control("therapist-detail-message", HTMLElement);
const browser = control("therapist-browser", HTMLElement);
const listPanel = control("therapist-list-panel", HTMLElement);
const overview = control("therapist-overview", HTMLElement);
const capabilityTrends = control("therapist-capability-trends", HTMLElement);
const capabilityContent = control("therapist-capability-content", HTMLDivElement);
const overviewChildField = control("therapist-workspace-child-field", HTMLLabelElement);
const overviewChild = control("therapist-workspace-child", HTMLSelectElement);
const more = control("therapist-more", HTMLButtonElement);
const assessments = control("therapist-assessments", HTMLAnchorElement);
const overviewAssessment = control("therapist-overview-assessment", HTMLAnchorElement);
const overviewReviews = control("therapist-overview-reviews", HTMLAnchorElement);
const childAssessment = control("therapist-child-assessment", HTMLAnchorElement);
const samples = control("therapist-samples-link", HTMLAnchorElement);
const annotations = control("therapist-annotations-link", HTMLAnchorElement);
const childSamples = control("therapist-child-samples", HTMLAnchorElement);
const childCollaboration = control("therapist-child-collaboration", HTMLAnchorElement);
const childTransfer = control("therapist-child-transfer", HTMLAnchorElement);
const childProfile = control("therapist-profile", HTMLElement);
const childProfileStatus = control("therapist-profile-status", HTMLDivElement);
const childTrainingLabel = control("therapist-child-training-label", HTMLElement);
const childTraining = control("therapist-child-training", HTMLElement);
const reports = control("therapist-reports", HTMLAnchorElement);
const overviewReports = control("therapist-overview-reports", HTMLAnchorElement);
const overviewCollaboration = control("therapist-overview-collaboration", HTMLAnchorElement);
const overviewNotifications = control("therapist-overview-notifications", HTMLAnchorElement);

let root: AbortController | null = null;
let reading: AbortController | null = null;
let childRead: AbortController | null = null;
let children: readonly ChildSummary[] = [];
let cursor: string | null = null;
let selected: string | null = null;
let writeTimer: ReturnType<typeof setTimeout> | undefined;
let expiry: ReturnType<typeof setTimeout> | undefined;
let archiveOnly = source !== null;

control("therapist-title", HTMLElement).textContent = title;
document.title = `${title} · 声伴`;
if (source) {
  page.dataset.archiveOnly = "";
  links(source.childId ?? null, source.orgId);
}

function links(
  childId: string | null,
  organizationId: string | null,
  scopes: readonly string[] = [],
): void {
  const url = workspacePath(path, childId, organizationId);
  if (url !== `${location.pathname}${location.search}`) history.replaceState(null, "", url);
  const home = control("therapist-home", HTMLAnchorElement);
  const archive = control("therapist-directory", HTMLAnchorElement);
  const plans = control("therapist-plans", HTMLAnchorElement);
  home.href = workspacePath("/therapist", childId, organizationId);
  archive.href = workspacePath("/therapist/children", childId, organizationId);
  control("therapist-browse", HTMLAnchorElement).href = archive.href;
  const back = control("plan-back", HTMLAnchorElement);
  back.href = archiveOnly
    ? childrenPath(source ?? { orgId: organizationId, childId })
    : directory
      ? home.href
      : "/account";
  back.setAttribute(
    "aria-label",
    archiveOnly ? "返回协同儿童详情" : directory ? "返回工作台" : "返回账号",
  );
  control("therapist-brand", HTMLAnchorElement).href = archiveOnly ? back.href : home.href;
  home.hidden = archiveOnly;
  (directory ? archive : home).setAttribute("aria-current", "page");
  const canPlan = !archiveOnly && (scopes.includes("plan.read") || scopes.includes("plan.write"));
  plans.href = workspacePath("/therapist/plans", childId, organizationId);
  plans.hidden = !canPlan;
  const detailPlan = control("therapist-child-plan", HTMLAnchorElement);
  detailPlan.href = plans.href;
  detailPlan.hidden = !canPlan;
  const canAssessChild = !archiveOnly && scopes.includes("assessment.write");
  const hasAssessmentChild =
    !archiveOnly &&
    (canAssessChild || children.some((child) => child.scopes?.includes("assessment.write")));
  const assessmentPath = workspacePath(
    "/therapist/assessments",
    canAssessChild ? childId : null,
    organizationId,
  );
  assessments.href = childAssessment.href = assessmentPath;
  assessments.hidden = !hasAssessmentChild;
  childAssessment.hidden = !canAssessChild;
  const subject = canAssessChild ? childId : null;
  samples.href = workspacePath("/therapist/samples", subject, organizationId);
  const childSampleQuery = new URL(samples.href);
  childSampleQuery.searchParams.set("from", directory ? "children" : "workspace");
  childSamples.href = childSampleQuery.pathname + childSampleQuery.search;
  const reviewQuery = new URL(
    workspacePath("/therapist/annotations", subject, organizationId),
    location.origin,
  );
  reviewQuery.searchParams.set("filter", "submitted");
  annotations.href = reviewQuery.pathname + reviewQuery.search;
  samples.hidden = annotations.hidden = !hasAssessmentChild;
  childSamples.hidden = !canAssessChild;
  const canReadChildReports = !archiveOnly && scopes.includes("report.read");
  const hasReportChild =
    !archiveOnly &&
    (canReadChildReports || children.some((child) => child.scopes?.includes("report.read")));
  reports.href = therapistReportsPath(organizationId, canReadChildReports ? childId : null);
  reports.hidden = !hasReportChild;
  for (const link of [overviewAssessment, overviewReviews, overviewReports])
    link.removeAttribute("href");
  if (canAssessChild || (!childId && hasAssessmentChild)) {
    overviewAssessment.href = assessmentPath;
    overviewReviews.href = annotations.href;
  }
  if (canReadChildReports || (!childId && hasReportChild)) overviewReports.href = reports.href;
  control("therapist-account", HTMLAnchorElement).href =
    `/account?${new URLSearchParams({ next: url })}`;
}

function clearDetails(text = "选择一名有权查看的儿童。", keepSelection = false): void {
  childRead?.abort();
  childRead = null;
  if (!keepSelection) selected = null;
  clearTrainingHistory();
  childTrainingLabel.hidden = childTraining.hidden = true;
  childTraining.textContent = "";
  childProfile.hidden = true;
  details.hidden = true;
  message.hidden = false;
  message.textContent = text;
  for (const id of ["therapist-child-name", "therapist-child-id", "therapist-age"])
    control(id, HTMLElement).textContent = "";
  for (const link of [childCollaboration, childTransfer]) {
    link.hidden = true;
    link.removeAttribute("href");
  }
  renderChildren();
}

function clear(): void {
  root?.abort();
  root = null;
  reading?.abort();
  reading = null;
  clearTimeout(writeTimer);
  clearTimeout(expiry);
  children = [];
  cursor = null;
  clearDetails();
  org.replaceChildren();
  overviewChild.replaceChildren();
  overviewChildField.hidden = true;
  control("therapist-name", HTMLElement).textContent = "";
  clearWorkspaceMetrics();
  capabilityContent.replaceChildren();
  capabilityTrends.hidden = true;
  scope.hidden = browser.hidden = overview.hidden = true;
  for (const link of [assessments, childAssessment]) {
    link.href = "/therapist/assessments";
    link.hidden = true;
  }
  reports.href = "/therapist/reports";
  reports.hidden = true;
  for (const link of [overviewAssessment, overviewReviews, overviewReports])
    link.removeAttribute("href");
  for (const link of [overviewCollaboration, overviewNotifications]) {
    link.hidden = true;
    link.removeAttribute("href");
  }
  for (const link of [samples, annotations, childSamples]) {
    link.hidden = true;
    link.removeAttribute("href");
  }
  control("therapist-plans", HTMLAnchorElement).hidden = true;
  control("therapist-child-plan", HTMLAnchorElement).hidden = true;
}

function renderChildren(): void {
  list.replaceChildren(
    ...children.map((child) => {
      const row = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.className = "plan-button";
      button.setAttribute("aria-pressed", String(selected === child.childId));
      const name = document.createElement("span");
      name.textContent = child.nickname;
      const age = document.createElement("small");
      age.textContent = child.ageYears === null ? "" : `${child.ageYears} 岁`;
      button.append(name, age);
      button.addEventListener("click", () => void select(child.childId));
      row.append(button);
      return row;
    }),
  );
  more.hidden = cursor === null;
}

async function linkChildCollaboration(
  orgId: string,
  childId: string,
  signal: AbortSignal,
): Promise<void> {
  const permitted = await readCollaborationContext({ orgId, childId }, signal).catch(() => null);
  if (!permitted || signal.aborted) return;
  const address = { orgId, childId, from: "therapist-children" } as const;
  childCollaboration.href = tasksPath(address);
  childCollaboration.hidden = false;
  if (permitted.canWrite) {
    childTransfer.href = tasksPath(address, "transfer");
    childTransfer.hidden = false;
  }
}

async function select(childId: string, linked = false): Promise<void> {
  const current = root;
  if (!current || (!linked && !children.some((child) => child.childId === childId))) return;
  clearDetails("正在核对儿童档案…");
  selected = childId;
  renderChildren();
  links(childId, org.value);
  const request = new AbortController();
  childRead = request;
  try {
    const signal = AbortSignal.any([current.signal, request.signal]);
    const child = linked
      ? await readArchive({ childId, orgId: org.value, groupId: source?.groupId }, signal)
      : await childDetail({ childId, organizationId: org.value }, signal);
    if (childRead !== request || current !== root) return;
    control("therapist-child-name", HTMLElement).textContent = child.nickname;
    control("therapist-child-id", HTMLElement).textContent = child.childId;
    control("therapist-age", HTMLElement).textContent =
      child.ageYears === null ? "未登记" : `${child.ageYears} 岁`;
    links(childId, org.value, child.scopes);
    message.hidden = true;
    details.hidden = false;
    if (!archiveOnly) {
      childProfile.hidden = false;
      void showRecognitionProfile(childProfileStatus, org.value, child.childId, signal);
      void linkChildCollaboration(org.value, child.childId, signal);
      if (child.scopes?.includes("progress.read")) {
        childTrainingLabel.hidden = childTraining.hidden = false;
        void showChildTrainingSummary(childTraining, org.value, child.childId, signal);
        showTrainingHistory(org.value, child.childId, signal);
      }
    }
  } catch (error) {
    if (childRead === request) {
      clearDetails(statusText(error));
      links(linked ? childId : null, org.value);
    }
  }
}

async function loadChildren(append = false, wanted: string | null = null): Promise<void> {
  const current = root;
  if (!current || !org.value || (append && !cursor)) return;
  reading?.abort();
  const request = new AbortController();
  reading = request;
  const query = search.value.trim();
  const previous = append ? cursor : null;
  if (!append) {
    children = [];
    cursor = null;
    clearDetails("正在查询授权儿童…");
    links(null, org.value);
  }
  more.disabled = true;
  try {
    const result = await childPage(
      org.value,
      query,
      previous,
      AbortSignal.any([current.signal, request.signal]),
    );
    if (request !== reading || current !== root) return;
    if (result.nextCursor !== null && result.nextCursor === previous)
      throw new PlanError("暂时无法继续读取列表。");
    const included = new Map(children.map((child) => [child.childId, child]));
    for (const child of result.children) included.set(child.childId, child);
    children = Array.from(included.values());
    cursor = result.nextCursor;
    renderChildren();
    if (selected === null) links(null, org.value);
    if (!append) {
      message.textContent = children.length
        ? "选择一名有权查看的儿童。"
        : "没有符合条件的授权儿童。";
      if (wanted && !query) {
        if (!children.some((child) => child.childId === wanted)) {
          const child = await childDetail(
            { childId: wanted, organizationId: org.value },
            request.signal,
          ).catch(() => null);
          if (request !== reading || current !== root) return;
          if (child !== null) children = [child, ...children];
        }
        if (children.some((child) => child.childId === wanted)) void select(wanted);
      }
    }
  } catch (error) {
    if (request !== reading) return;
    children = [];
    cursor = null;
    clearDetails(statusText(error));
    links(null, org.value);
    retry.hidden = false;
  } finally {
    if (request === reading) more.disabled = false;
  }
}

async function load(): Promise<void> {
  const organization = parameter("orgId");
  const wanted = parameter("childId");
  clear();
  const request = new AbortController();
  root = request;
  retry.hidden = true;
  page.setAttribute("aria-busy", "true");
  notice.textContent = "正在核对机构和儿童授权…";
  try {
    const query = new URLSearchParams(location.search);
    if ((query.has("orgId") && !organization) || (query.has("childId") && !wanted)) {
      throw new PlanError("链接中的机构或儿童编号无效。", 422);
    }
    const session = await restoreSession(request.signal);
    if (root !== request) return;
    const memberships = directory ? staffOrganizations(session) : currentOrganizations(session);
    const active =
      memberships.find((member) => member.orgId === organization) ??
      (organization === null ? memberships[0] : undefined);
    if (!active) {
      throw new PlanError(
        directory
          ? "当前账号无法读取指定机构的儿童档案。"
          : "当前账号在指定机构没有有效康复师资格。",
        403,
      );
    }
    archiveOnly = directory && (source !== null || active.role !== "therapist");
    page.toggleAttribute("data-archive-only", archiveOnly);
    const remaining =
      Math.min(Date.parse(active.expiresAt), Date.parse(session.meta.sessionExpiresAt)) -
      Date.parse(session.meta.serverTime);
    expiry = setTimeout(() => void load(), Math.min(Math.max(0, remaining), 2_147_483_647));
    org.replaceChildren(
      ...memberships.map((member) => new Option(`机构 · ${member.orgId.slice(-8)}`, member.orgId)),
    );
    org.value = active.orgId;
    org.disabled = source !== null;
    control("therapist-name", HTMLElement).textContent = session.data.displayName;
    control("therapist-workspace-label", HTMLElement).textContent = archiveOnly
      ? "儿童档案 · 只读"
      : "康复师工作区";
    links(wanted, active.orgId);
    notice.textContent = "";
    scope.hidden = false;
    if (directory) {
      browser.hidden = false;
      listPanel.hidden = source !== null;
      browser.classList.toggle("therapist-browser-linked", source !== null);
      if (source && wanted) await select(wanted, true);
      else await loadChildren(false, wanted);
    } else {
      const allowed = await listChildren(active.orgId, request.signal);
      if (root !== request) return;
      children = allowed;
      const selectedChild = allowed.find((child) => child.childId === wanted);
      const inaccessible = Boolean(wanted && !selectedChild);
      overviewChild.replaceChildren(
        new Option("全部授权儿童", ""),
        ...allowed.map((child) => new Option(child.nickname, child.childId)),
      );
      if (inaccessible) {
        const missing = new Option("原儿童已不可查看", "unavailable");
        missing.disabled = true;
        overviewChild.prepend(missing);
        overviewChild.value = missing.value;
        overviewChildField.hidden = false;
        notice.textContent = "当前儿童无法读取，请重新选择。";
        return;
      }
      links(selectedChild?.childId ?? null, active.orgId, selectedChild?.scopes);
      overviewChild.value = selectedChild?.childId ?? "";
      overviewChildField.hidden = allowed.length === 0;
      showWorkspaceMetrics(
        {
          orgId: active.orgId,
          childId: selectedChild?.childId ?? null,
          visibleChildCount: selectedChild ? 1 : allowed.length,
        },
        request.signal,
      );
      const query = new URLSearchParams({ orgId: active.orgId, from: "therapist" });
      if (active.actions.includes("collaboration.read")) {
        overviewCollaboration.href = `/collaboration/tasks?${query}`;
        overviewCollaboration.hidden = false;
      }
      if (canOpenInbox(active)) {
        overviewNotifications.href = `/collaboration/notifications?${query}`;
        overviewNotifications.hidden = false;
      }
      overview.hidden = false;
      if (allowed.length) {
        capabilityTrends.hidden = false;
        showCapabilityTrends(
          capabilityContent,
          active.orgId,
          selectedChild?.childId ?? null,
          request.signal,
        );
      }
    }
  } catch (error) {
    if (root !== request) return;
    clear();
    notice.textContent = statusText(error);
    retry.hidden = false;
  } finally {
    if (root === request || root === null) page.setAttribute("aria-busy", "false");
  }
}

org.addEventListener("change", () => {
  search.value = "";
  links(null, org.value);
  void load();
});
overviewChild.addEventListener("change", () => {
  if (!root || root.signal.aborted || !org.value || directory) return;
  const child = children.find((entry) => entry.childId === overviewChild.value);
  if (overviewChild.value && !child) return;
  history.replaceState(history.state, "", workspacePath(path, child?.childId ?? null, org.value));
  void load();
});
search.addEventListener("input", () => {
  clearTimeout(writeTimer);
  reading?.abort();
  children = [];
  cursor = null;
  clearDetails("正在查询授权儿童…");
  links(null, org.value);
  writeTimer = setTimeout(() => void loadChildren(), 200);
});
more.addEventListener("click", () => void loadChildren(true));
retry.addEventListener("click", () => void load());
window.addEventListener("popstate", () => void load());
window.addEventListener("pagehide", clear);
window.addEventListener("pageshow", (event) => {
  if (event.persisted) void load();
});
window.addEventListener("focus", () => {
  if (!page.matches('[aria-busy="true"]')) void load();
});
void load();
