import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/duotone/style.css";
import "../plans/style.css";
import "./style.css";
import { AccountError } from "../account/api.ts";
import type { IdentityResponse } from "../account/contracts.ts";
import { sameId } from "../grants/api/primitives.ts";
import { PlanError } from "../plans/api.ts";
import { control, sameSession, workspacePath } from "../plans/navigation.ts";
import {
  assessmentChildren,
  assessmentOrganizations,
  readIdentity,
} from "../therapist-assessments/access.ts";
import { AnnotationPanel } from "./annotation.ts";
import type { Draft } from "./annotation.ts";
import { listSamples, readSample, SampleError, writeAnnotation } from "./api.ts";
import type { Scope } from "./api.ts";
import { SampleAudio } from "./audio.ts";
import type { Detail, Operation, SampleSummary } from "./contracts.ts";
import { annotationStatuses, sources } from "./contracts.ts";
import { dateTime, element, link } from "./elements.ts";
import { inferredSource, readLocation, samplePath, sourcePath } from "./navigation.ts";
import type { LocationState, Page } from "./navigation.ts";
import { inferences, sampleTitle, segments } from "./view.ts";

interface Workspace {
  readonly scope: Scope;
  readonly identity: IdentityResponse;
  readonly signal: AbortSignal;
}

const mode: Page = document.body.dataset.samplesPage === "annotations" ? "annotations" : "analysis";
const main = control("samples-main", HTMLElement);
const rootNotice = control("samples-notice", HTMLParagraphElement);
const selectors = control("samples-scope", HTMLElement);
const orgPicker = control("samples-org", HTMLSelectElement);
const childPicker = control("samples-child", HTMLSelectElement);
const subject = control("samples-subject", HTMLParagraphElement);
const navigator = control("samples-picker", HTMLElement);
const choice = control("samples-item", HTMLSelectElement);
const filter = control("samples-filter", HTMLSelectElement);
const listNotice = control("samples-list-notice", HTMLParagraphElement);
const more = control("samples-load-more", HTMLButtonElement);
const detailRoot = control("samples-detail", HTMLElement);
const detailNotice = control("samples-detail-notice", HTMLParagraphElement);
const retry = control("samples-retry", HTMLButtonElement);
const refresh = control("samples-refresh", HTMLButtonElement);
const replay = control("samples-retry-operation", HTMLButtonElement);
const signedOut = control("samples-sign-in", HTMLAnchorElement);
const back = control("samples-back", HTMLAnchorElement);

let route: LocationState | null = null;
let loading: AbortController | null = null;
let reading: AbortController | null = null;
let workspace: Workspace | null = null;
let expires: ReturnType<typeof setTimeout> | undefined;
let listed: readonly SampleSummary[] = [];
let cursor: string | null = null;
let listing = false;
let detail: Detail | null = null;
let player: SampleAudio | null = null;
let editor: AnnotationPanel | null = null;
let operation: Operation | null = null;
let writing = false;
let conflict = false;

function askLeave(): boolean {
  return (
    !(editor?.draft || operation) ||
    window.confirm("当前有未保存的内容或待确认的操作。要离开此样本吗？")
  );
}

function note(error: unknown): string {
  return error instanceof SampleError || error instanceof AccountError || error instanceof PlanError
    ? error.message
    : "当前网络或服务不可用，请稍后重试。";
}

function status(error: unknown): number {
  return error instanceof SampleError || error instanceof AccountError || error instanceof PlanError
    ? error.status
    : 0;
}

function clearDetail(): void {
  reading?.abort();
  reading = null;
  player?.stop();
  player = null;
  editor?.closeReview();
  editor = null;
  detail = null;
  operation = null;
  writing = false;
  conflict = false;
  detailRoot.replaceChildren();
  detailNotice.textContent = "";
  replay.hidden = true;
  refresh.hidden = true;
}

function clearWorkspace(): void {
  loading?.abort();
  loading = null;
  workspace = null;
  clearTimeout(expires);
  clearDetail();
  listed = [];
  cursor = null;
  listing = false;
  navigator.hidden = true;
  selectors.hidden = true;
  subject.textContent = "";
  more.hidden = true;
}

function setLocation(state: LocationState, replace = false): void {
  route = state;
  const path = samplePath(mode, state);
  if (replace) history.replaceState(null, "", path);
  else history.pushState(null, "", path);
  back.href = sourcePath(state);
  control("samples-home", HTMLAnchorElement).href = workspacePath(
    "/therapist",
    state.childId,
    state.orgId,
  );
  control("samples-directory", HTMLAnchorElement).href = workspacePath(
    "/therapist/children",
    state.childId,
    state.orgId,
  );
  control("samples-assessments", HTMLAnchorElement).href = workspacePath(
    "/therapist/assessments",
    state.childId,
    state.orgId,
  );
  control("samples-analysis", HTMLAnchorElement).href = samplePath("analysis", {
    ...state,
    from: mode === "annotations" ? "annotations" : state.from,
  });
  control("samples-annotations", HTMLAnchorElement).href = samplePath("annotations", {
    ...state,
    from: mode === "analysis" ? "samples" : state.from,
  });
}

async function verifySession(active: Workspace, signal: AbortSignal): Promise<IdentityResponse> {
  const current = await readIdentity(signal);
  if (!sameSession(active.identity, current))
    throw new SampleError("账号会话已更换，请重新打开样本。", 401);
  if (!assessmentOrganizations(current).some((member) => sameId(member.orgId, active.scope.orgId)))
    throw new SampleError("当前机构的样本访问权限已失效。", 403);
  return current;
}

function renderChoices(): void {
  const sampleId = route?.sampleId ?? "";
  const options = listed.map((item) => {
    const state = item.annotationStatus ? ` · ${annotationStatuses[item.annotationStatus]}` : "";
    return new Option(
      `${sources[item.source]} · ${dateTime(item.createdAt)} · ${item.sampleId.slice(-8)}${state}`,
      item.sampleId,
    );
  });
  if (detail && !listed.some((item) => sameId(item.sampleId, detail?.sample.sampleId ?? ""))) {
    options.unshift(
      new Option(
        `${sources[detail.sample.source]} · ${dateTime(detail.sample.createdAt)}`,
        detail.sample.sampleId,
      ),
    );
  }
  choice.replaceChildren(new Option("选择语音样本", ""), ...options);
  choice.value = sampleId;
  choice.disabled = options.length === 0;
  more.hidden = cursor === null;
}

async function loadList(active: Workspace, append = false): Promise<void> {
  if (listing || !route) return;
  listing = true;
  more.disabled = true;
  listNotice.textContent = append ? "正在读取更多样本…" : "正在读取授权样本…";
  const filters = {
    submitted: mode === "annotations" && route.submitted,
    assessmentId: route.assessmentId,
  };
  try {
    const result = await listSamples(active.scope, filters, append ? cursor : null, active.signal);
    if (workspace !== active) return;
    listed = append
      ? [
          ...listed,
          ...result.items.filter(
            (item) => !listed.some((previous) => sameId(previous.sampleId, item.sampleId)),
          ),
        ]
      : result.items;
    cursor = result.nextCursor;
    listNotice.textContent = listed.length
      ? ""
      : filters.submitted
        ? "当前范围暂无待复核样本。"
        : "当前范围暂无可选样本。";
    renderChoices();
  } catch (error) {
    if (workspace === active) {
      listNotice.textContent = note(error);
      if (status(error) === 401) reportAccess(error);
      else if (!append) retry.hidden = false;
    }
  } finally {
    if (workspace === active) {
      listing = false;
      more.disabled = false;
    }
  }
}

function showDetail(value: Detail, active: Workspace, retained?: Draft): void {
  if (!route) return;
  player?.stop();
  editor?.closeReview();
  detail = value;
  editor = null;
  player = new SampleAudio(
    active.scope,
    value,
    (signal) => verifySession(active, signal),
    () => {
      if (active === workspace) void fetchDetail({ automatic: true });
    },
    mode === "analysis",
  );
  const selected = route;
  const target = (inferenceId?: string) =>
    samplePath("annotations", {
      ...selected,
      from: "samples",
      inferenceId: inferenceId ?? selected.inferenceId,
    });
  const overview = element("section", "", "plan-card sample-card");
  overview.append(
    element("h2", mode === "analysis" ? "原始样本与模型对比" : "原音与识别证据"),
    element("p", sampleTitle(value), "sample-message"),
    player.view,
    inferences(value, selected.inferenceId, mode === "analysis" ? target : undefined),
  );
  if (mode === "analysis") {
    detailRoot.replaceChildren(overview, segments(value, player, target));
  } else {
    editor = new AnnotationPanel(
      value,
      active.identity.data.userId,
      selected.inferenceId,
      (next) => {
        if (active !== workspace || writing || operation || conflict) return;
        operation = next;
        void runOperation();
      },
      retained,
    );
    overview.append(
      link("查看样本分析", samplePath("analysis", { ...selected, from: "annotations" })),
    );
    detailRoot.replaceChildren(overview, editor.view);
  }
  editor?.setBusy(writing || operation !== null || conflict);
  renderChoices();
}

function assertMatches(value: Detail, active: Workspace, state: LocationState): void {
  if (
    !sameId(value.sample.childId, active.scope.childId) ||
    (state.assessmentId &&
      (!value.sample.assessmentId || !sameId(state.assessmentId, value.sample.assessmentId)))
  ) {
    throw new SampleError("样本与当前儿童或评估的范围不一致。", 404);
  }
}

function reportAccess(error: unknown): void {
  clearWorkspace();
  rootNotice.textContent = note(error);
  retry.hidden = false;
  signedOut.hidden = status(error) !== 401;
  main.setAttribute("aria-busy", "false");
}

async function fetchDetail(
  options: {
    readonly preloaded?: Detail;
    readonly automatic?: boolean;
    readonly saved?: boolean;
  } = {},
): Promise<void> {
  const active = workspace;
  const selected = route;
  if (!active || !selected?.sampleId || (options.automatic && writing)) return;
  reading?.abort();
  const read = new AbortController();
  reading = read;
  const signal = AbortSignal.any([read.signal, active.signal]);
  const draft = options.saved ? undefined : editor?.draft;
  player?.stop();
  refresh.hidden = false;
  refresh.disabled = true;
  if (!options.automatic && !options.saved) detailNotice.textContent = "正在读取当前样本…";
  try {
    const value =
      options.preloaded ?? (await readSample(active.scope.orgId, selected.sampleId, signal));
    await verifySession(active, signal);
    signal.throwIfAborted();
    if (reading !== read || workspace !== active || route !== selected) return;
    assertMatches(value, active, selected);
    if (
      options.automatic &&
      draft &&
      value.mediaAccess.status !== "expired" &&
      detail?.currentRevision !== value.currentRevision
    ) {
      conflict = true;
      editor?.setBusy(true);
      detailNotice.textContent = "服务端已有新的修订。读取当前修订可保留现有输入。";
      return;
    }
    conflict = false;
    showDetail(value, active, draft);
    if (!options.automatic && !options.saved) {
      detailNotice.textContent = operation
        ? "已读取当前状态。可重试原操作以取得回执。"
        : draft
          ? "已读取当前修订，保留了尚未提交的输入。"
          : "";
    }
  } catch (error) {
    if (signal.aborted || workspace !== active) return;
    if (status(error) === 401 || status(error) === 403) reportAccess(error);
    else if (status(error) === 404 || status(error) === 410) {
      clearDetail();
      detailNotice.textContent = note(error);
      refresh.hidden = false;
    } else {
      detailNotice.textContent = note(error);
    }
  } finally {
    if (workspace === active) refresh.disabled = false;
  }
}

async function runOperation(): Promise<void> {
  const active = workspace;
  const pending = operation;
  const sample = detail?.sample;
  if (!active || !pending || !sample || writing) return;
  writing = true;
  editor?.closeReview();
  editor?.setBusy(true);
  replay.hidden = true;
  refresh.disabled = true;
  detailNotice.textContent = "正在提交标注操作…";
  try {
    const identity = await verifySession(active, active.signal);
    const result = await writeAnnotation(
      active.scope,
      sample.sampleId,
      pending,
      identity.meta.csrfToken,
      active.signal,
    );
    if (workspace !== active || operation !== pending) return;
    operation = null;
    detailNotice.textContent = `修订 ${result.revision} · ${annotationStatuses[result.status]}`;
    await fetchDetail({ saved: true });
    void loadList(active);
  } catch (error) {
    if (workspace !== active || operation !== pending) return;
    const response = status(error);
    if ([401, 403, 404, 410].includes(response)) {
      reportAccess(error);
    } else if (response >= 400 && response < 500 && response !== 429) {
      operation = null;
      conflict = response === 409;
      detailNotice.textContent = note(error);
    } else {
      detailNotice.textContent = "操作结果暂未确认。可读取当前修订，或重试同一次操作。";
      replay.hidden = false;
    }
  } finally {
    if (workspace === active) {
      writing = false;
      refresh.disabled = false;
      editor?.setBusy(operation !== null || conflict);
    }
  }
}

async function loadWorkspace(): Promise<void> {
  clearWorkspace();
  const request = new AbortController();
  loading = request;
  retry.hidden = true;
  signedOut.hidden = true;
  rootNotice.textContent = "正在核对机构和儿童授权…";
  main.setAttribute("aria-busy", "true");
  try {
    const initial = readLocation();
    setLocation({ ...initial, from: initial.from ?? inferredSource(mode) }, true);
    const identity = await readIdentity(request.signal);
    if (loading !== request) return;
    const memberships = assessmentOrganizations(identity);
    if (!memberships.length) throw new SampleError("当前账号没有获准的儿童评估范围。", 403);
    selectors.hidden = false;
    orgPicker.replaceChildren(
      new Option("选择机构", ""),
      ...memberships.map((member) => new Option(`机构 · ${member.orgId.slice(-8)}`, member.orgId)),
    );
    childPicker.replaceChildren(new Option("选择儿童", ""));
    childPicker.disabled = true;
    orgPicker.value = "";
    const membership = initial.orgId
      ? memberships.find((member) => sameId(member.orgId, initial.orgId ?? ""))
      : memberships.length === 1
        ? memberships[0]
        : undefined;
    if (!membership) {
      rootNotice.textContent = initial.orgId
        ? "当前账号无权进入该机构的样本工作区。"
        : "请选择机构。";
      return;
    }
    const orgId = membership.orgId;
    orgPicker.value = orgId;
    const children = await assessmentChildren(orgId, request.signal);
    if (loading !== request) return;
    childPicker.replaceChildren(
      new Option("选择儿童", ""),
      ...children.map((child) => new Option(child.nickname, child.childId)),
    );
    childPicker.disabled = children.length === 0;
    const preloaded =
      initial.sampleId && !initial.childId
        ? await readSample(orgId, initial.sampleId, request.signal)
        : undefined;
    if (loading !== request || !route) return;
    const childId =
      initial.childId ??
      preloaded?.sample.childId ??
      (children.length === 1 ? children[0]?.childId : undefined);
    const child = children.find((item) => childId && sameId(item.childId, childId));
    setLocation({ ...route, orgId, childId: child?.childId ?? initial.childId }, true);
    if (!child) {
      rootNotice.textContent = childId
        ? "当前机构没有该儿童的样本访问范围。"
        : children.length
          ? "请选择儿童。"
          : "当前机构暂无获准的儿童。";
      return;
    }
    subject.textContent = `当前儿童 · ${child.nickname}`;
    childPicker.value = child.childId;
    navigator.hidden = false;
    filter.value = route.submitted ? "submitted" : "all";
    rootNotice.textContent = "";
    const active: Workspace = {
      identity,
      scope: { orgId, childId: child.childId },
      signal: request.signal,
    };
    workspace = active;
    const expiry = Math.min(
      Date.parse(membership.expiresAt),
      Date.parse(identity.meta.sessionExpiresAt),
    );
    expires = setTimeout(
      () => {
        if (workspace === active) void loadWorkspace();
      },
      Math.max(0, Math.min(expiry - Date.parse(identity.meta.serverTime), 2_147_483_647)),
    );
    await Promise.all([loadList(active), fetchDetail({ preloaded })]);
  } catch (error) {
    if (loading !== request) return;
    reportAccess(error);
  } finally {
    if (loading === request) main.setAttribute("aria-busy", "false");
  }
}

function chooseScope(changes: Partial<LocationState>): void {
  if (!route) return;
  if (!askLeave()) {
    orgPicker.value = route.orgId ?? "";
    childPicker.value = route.childId ?? "";
    filter.value = route.submitted ? "submitted" : "all";
    return;
  }
  setLocation({ ...route, sampleId: null, inferenceId: null, ...changes });
  void loadWorkspace();
}

orgPicker.addEventListener("change", () =>
  chooseScope({ orgId: orgPicker.value || null, childId: null, assessmentId: null }),
);
childPicker.addEventListener("change", () =>
  chooseScope({ childId: childPicker.value || null, assessmentId: null }),
);
filter.addEventListener("change", () => chooseScope({ submitted: filter.value === "submitted" }));
choice.addEventListener("change", () => {
  if (!route) return;
  if (!askLeave()) {
    choice.value = route.sampleId ?? "";
    return;
  }
  const id = choice.value || null;
  clearDetail();
  setLocation({ ...route, sampleId: id, inferenceId: null });
  if (id) void fetchDetail();
});
more.addEventListener("click", () => {
  if (workspace && cursor) void loadList(workspace, true);
});
retry.addEventListener("click", () => {
  if (askLeave()) void loadWorkspace();
});
refresh.addEventListener("click", () => {
  if (!writing) void fetchDetail();
});
replay.addEventListener("click", () => void runOperation());
document.addEventListener("visibilitychange", () => {
  if (document.hidden) player?.stop("页面已转入后台，原音已停止。");
  else if (detail) void fetchDetail({ automatic: true });
});
window.addEventListener("offline", () => player?.stop("已断开网络，原音已停止。"));
window.addEventListener("beforeunload", (event) => {
  if (editor?.draft || operation) {
    event.preventDefault();
    event.returnValue = "";
  }
});
window.addEventListener("popstate", () => {
  if (!askLeave() && route) setLocation(route);
  else void loadWorkspace();
});
window.addEventListener("pagehide", clearWorkspace);
window.addEventListener("pageshow", (event) => {
  if (event.persisted) void loadWorkspace();
});
void loadWorkspace();
