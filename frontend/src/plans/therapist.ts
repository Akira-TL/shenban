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
import { samplePath } from "../therapist-samples/navigation.ts";
import { showCapabilityTrends } from "./therapist/capability-trends.ts";
import { showChildTrainingSummary } from "./therapist/child-training-summary.ts";
import {
  dashboardRoute,
  directoryRoute,
  mountWorkspaceNavigation,
  replaceWorkspaceScope,
  workspaceRoute,
} from "./therapist/navigation.ts";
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

const source = workspaceRoute() === directoryRoute ? archiveSource() : null;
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
const overviewPlan = page.querySelector<HTMLAnchorElement>(
  '[data-therapist-source="therapist-plans"]',
);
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
let sidebarDirectory: {
  readonly orgId: string;
  readonly children: readonly ChildSummary[];
} | null = null;
let cursor: string | null = null;
let selected: string | null = null;
let writeTimer: ReturnType<typeof setTimeout> | undefined;
let expiry: ReturnType<typeof setTimeout> | undefined;
let archiveOnly = source !== null;

function shellLinks(childId: string | null, organizationId: string | null): void {
  const directory = workspaceRoute() === directoryRoute;
  const home = control("therapist-home", HTMLAnchorElement);
  const archive = control("therapist-directory", HTMLAnchorElement);
  home.href = workspacePath(dashboardRoute, childId, organizationId);
  archive.href = workspacePath(directoryRoute, childId, organizationId);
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
  (directory ? home : archive).removeAttribute("aria-current");
  (directory ? archive : home).setAttribute("aria-current", "page");
}

function businessLink(link: HTMLAnchorElement, href: string | null, hide = true): void {
  if (href) link.href = href;
  else link.removeAttribute("href");
  if (hide) link.hidden = href === null;
  else if (href) link.removeAttribute("aria-disabled");
  else link.setAttribute("aria-disabled", "true");
}

function businessDestinations(
  organizationId: string | null,
  childId: string | null,
  eligible: readonly ChildSummary[],
) {
  const permitted = (...scopes: string[]): boolean =>
    eligible.some((entry) => scopes.some((scope) => entry.scopes?.includes(scope)));
  const plan = permitted("plan.read", "plan.write")
    ? workspacePath("/therapist/plans", childId, organizationId)
    : null;
  const assessment = permitted("assessment.write")
    ? workspacePath("/therapist/assessments", childId, organizationId)
    : null;
  const from = workspaceRoute() === directoryRoute ? "children" : "workspace";
  const sampleContext = {
    orgId: organizationId,
    childId,
    from,
    sampleId: null,
    inferenceId: null,
    assessmentId: null,
    submitted: false,
  } as const;
  const sample = assessment ? samplePath("analysis", sampleContext) : null;
  const review = assessment
    ? samplePath("annotations", { ...sampleContext, submitted: true })
    : null;
  const report = permitted("report.read") ? therapistReportsPath(organizationId, childId) : null;
  return { plan, assessment, sample, review, report };
}

function businessLinks(
  organizationId: string | null,
  child: ChildSummary | null = null,
  pending = false,
): void {
  const childId = child?.childId ?? null;
  const eligible = organizationId && !archiveOnly ? children : [];
  const known =
    !archiveOnly && sidebarDirectory?.orgId === organizationId ? sidebarDirectory.children : [];
  const fallback = businessDestinations(organizationId, null, [...eligible, ...known]);
  const scoped = businessDestinations(
    organizationId,
    childId,
    pending || !organizationId || archiveOnly ? [] : child ? [child] : eligible,
  );
  businessLink(control("therapist-plans", HTMLAnchorElement), scoped.plan ?? fallback.plan);
  businessLink(assessments, scoped.assessment ?? fallback.assessment);
  businessLink(samples, scoped.sample ?? fallback.sample);
  businessLink(annotations, scoped.review ?? fallback.review);
  businessLink(reports, scoped.report ?? fallback.report);
  businessLink(control("therapist-child-plan", HTMLAnchorElement), childId ? scoped.plan : null);
  businessLink(childAssessment, childId ? scoped.assessment : null);
  businessLink(childSamples, childId ? scoped.sample : null);
  businessLink(overviewAssessment, scoped.assessment, false);
  businessLink(overviewReviews, scoped.review, false);
  businessLink(overviewReports, scoped.report, false);
  if (overviewPlan) businessLink(overviewPlan, scoped.plan, false);
  const next = workspacePath(workspaceRoute(), childId, organizationId);
  control("therapist-account", HTMLAnchorElement).href = organizationId
    ? `/account?${new URLSearchParams({ next })}`
    : "/account";
}

function showScope(organizationId: string, child: ChildSummary | null = null): void {
  const childId = child?.childId ?? null;
  replaceWorkspaceScope(childId, organizationId);
  shellLinks(childId, organizationId);
  businessLinks(organizationId, child);
}

function clearDetails(text = "选择一名有权查看的儿童。"): void {
  childRead?.abort();
  childRead = null;
  selected = null;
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

function clear(pendingOrganization: string | null = null): void {
  root?.abort();
  root = null;
  reading?.abort();
  reading = null;
  clearTimeout(writeTimer);
  clearTimeout(expiry);
  if (sidebarDirectory?.orgId !== pendingOrganization) sidebarDirectory = null;
  children = [];
  businessLinks(pendingOrganization, null, true);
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
  for (const link of [overviewCollaboration, overviewNotifications]) {
    link.hidden = true;
    link.removeAttribute("href");
  }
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
  const orgId = org.value;
  if (!current || !orgId) return;
  clearDetails("正在核对儿童档案…");
  businessLinks(orgId, null, true);
  const request = new AbortController();
  childRead = request;
  try {
    const signal = AbortSignal.any([current.signal, request.signal]);
    const child = linked
      ? await readArchive({ childId, orgId, groupId: source?.groupId }, signal)
      : await childDetail({ childId, organizationId: orgId }, signal);
    if (childRead !== request || current !== root) return;
    selected = child.childId;
    if (!linked && !children.some((entry) => entry.childId === selected)) {
      children = [child, ...children];
    }
    renderChildren();
    control("therapist-child-name", HTMLElement).textContent = child.nickname;
    control("therapist-child-id", HTMLElement).textContent = child.childId;
    control("therapist-age", HTMLElement).textContent =
      child.ageYears === null ? "未登记" : `${child.ageYears} 岁`;
    showScope(orgId, child);
    message.hidden = true;
    details.hidden = false;
    if (!archiveOnly) {
      childProfile.hidden = false;
      void showRecognitionProfile(childProfileStatus, orgId, child.childId, signal);
      void linkChildCollaboration(orgId, child.childId, signal);
      if (child.scopes?.includes("progress.read")) {
        childTrainingLabel.hidden = childTraining.hidden = false;
        void showChildTrainingSummary(childTraining, orgId, child.childId, signal);
        showTrainingHistory(orgId, child.childId, signal);
      }
    }
  } catch (error) {
    if (childRead === request) {
      clearDetails(statusText(error));
      shellLinks(linked ? childId : null, orgId);
      retry.hidden = false;
    }
  }
}

async function loadChildren(append = false, wanted: string | null = null): Promise<void> {
  const current = root;
  const orgId = org.value;
  if (!current || !orgId || (append && !cursor)) return;
  reading?.abort();
  const request = new AbortController();
  reading = request;
  const query = search.value.trim();
  const previous = append ? cursor : null;
  if (!append) {
    children = [];
    cursor = null;
    clearDetails("正在查询授权儿童…");
  }
  more.disabled = true;
  try {
    const result = await childPage(
      orgId,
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
    if (!query) sidebarDirectory = { orgId, children };
    cursor = result.nextCursor;
    renderChildren();
    if (append) {
      const child = children.find((entry) => entry.childId === selected);
      businessLinks(orgId, child, childRead !== null && !child);
    } else {
      message.textContent = children.length
        ? "选择一名有权查看的儿童。"
        : "没有符合条件的授权儿童。";
      if (wanted && (!query || children.some((child) => child.childId === wanted))) {
        await select(wanted);
      } else showScope(orgId);
    }
  } catch (error) {
    if (request !== reading) return;
    children = [];
    sidebarDirectory = null;
    cursor = null;
    clearDetails(statusText(error));
    businessLinks(null);
    retry.hidden = false;
  } finally {
    if (request === reading) more.disabled = false;
  }
}

async function load(): Promise<void> {
  const directory = workspaceRoute() === directoryRoute;
  const organization = parameter("orgId");
  const wanted = parameter("childId");
  clear(organization);
  archiveOnly = directory && (archiveOnly || source !== null);
  page.toggleAttribute("data-archive-only", archiveOnly);
  shellLinks(wanted, organization);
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
    shellLinks(wanted, active.orgId);
    businessLinks(active.orgId, null, true);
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
      sidebarDirectory = { orgId: active.orgId, children: allowed };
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
        shellLinks(null, active.orgId);
        businessLinks(active.orgId, null, true);
        return;
      }
      showScope(active.orgId, selectedChild);
      overviewChild.value = selectedChild?.childId ?? "";
      overviewChildField.hidden = allowed.length === 0;
      showWorkspaceMetrics(
        {
          orgId: active.orgId,
          childId: selectedChild?.childId ?? null,
          authorizedChildren: selectedChild ? [selectedChild] : allowed,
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
    shellLinks(null, null);
    notice.textContent = statusText(error);
    retry.hidden = false;
  } finally {
    if (root === request || root === null) page.setAttribute("aria-busy", "false");
  }
}

export function mountTherapistWorkspace(renderDashboard: (dashboard: boolean) => void): void {
  const restore = (): void => {
    search.value = "";
    renderDashboard(workspaceRoute() === dashboardRoute);
    void load();
  };
  org.addEventListener("change", () => {
    replaceWorkspaceScope(null, org.value);
    restore();
  });
  overviewChild.addEventListener("change", () => {
    if (!root || !org.value) return;
    const child = children.find((entry) => entry.childId === overviewChild.value);
    if (overviewChild.value && !child) return;
    replaceWorkspaceScope(child?.childId ?? null, org.value);
    void load();
  });
  search.addEventListener("input", () => {
    clearTimeout(writeTimer);
    reading?.abort();
    reading = null;
    businessLinks(org.value, null, true);
    children = [];
    cursor = null;
    clearDetails("正在查询授权儿童…");
    replaceWorkspaceScope(null, org.value);
    shellLinks(null, org.value);
    writeTimer = setTimeout(() => void loadChildren(), 200);
  });
  more.addEventListener("click", () => void loadChildren(true));
  retry.addEventListener("click", () => void load());
  mountWorkspaceNavigation(page, restore);
  window.addEventListener("pagehide", () => clear());
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) restore();
  });
  window.addEventListener("focus", () => {
    if (!page.matches('[aria-busy="true"]')) void load();
  });
  restore();
}
