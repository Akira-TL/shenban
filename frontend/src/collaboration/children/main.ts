import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/duotone/style.css";
import "@phosphor-icons/web/bold/style.css";
import "../../plans/style.css";
import "./style.css";
import { restoreSession } from "../../account/api.ts";
import { isUuid, sameId } from "../../grants/api/primitives.ts";
import { periodFor, type Period } from "../../parent-overview/contracts.ts";
import { PlanError } from "../../plans/api.ts";
import type { ChildSummary } from "../../plans/contracts.ts";
import {
  accessDenied,
  readArchive,
  readChildren,
  readCurrentPlan,
  readOrganization,
  readPart,
  readProfile,
  readProgress,
  readSignedReports,
  responseStatus,
  staffOrganizations,
  type ChildTarget,
  type Reading,
} from "./api.ts";
import { childrenPath, readAddress, type ChildrenAddress } from "./routes.ts";
import { ChildrenView, mayReadPlan, mayReadProgress } from "./view.ts";

interface Scope {
  readonly orgId: string;
  readonly groupId: string | null;
  readonly period: Period;
  readonly signal: AbortSignal;
}

interface RowSummary {
  readonly plan: Reading<Awaited<ReturnType<typeof readCurrentPlan>>>;
  readonly model: Reading<Awaited<ReturnType<typeof readProfile>>>;
}

const view = new ChildrenView((childId) => {
  void choose(childId);
  if (matchMedia("(max-width: 48rem)").matches) view.focusSummary();
});
const children = new Map<string, ChildSummary>();
const summaries = new Map<string, RowSummary>();
const cursors = new Set<string>();
let address: ChildrenAddress = { orgId: null };
let organizationRead: AbortController | null = null;
let directoryRead: AbortController | null = null;
let summaryRead: AbortController | null = null;
let childRead: AbortController | null = null;
let scope: Scope | null = null;
let cursor: string | null = null;
let expiry: ReturnType<typeof setTimeout> | undefined;
let searchTimer: ReturnType<typeof setTimeout> | undefined;
let checkingChild = false;

function writeAddress(next: ChildrenAddress): void {
  address = next;
  const path = childrenPath(next);
  if (path !== `${location.pathname}${location.search}`) {
    history.replaceState(history.state, "", path);
  }
  view.links(next);
}

function paintRows(): void {
  view.showRows([...children.values()], cursor, address.childId ?? null, address.orgId);
  for (const [childId, { plan, model }] of summaries) view.rowSummary(childId, plan, model);
}

function cancelChild(message: string): void {
  childRead?.abort();
  childRead = null;
  checkingChild = false;
  view.clearDetails(message);
}

function clearDirectory(): void {
  clearTimeout(searchTimer);
  directoryRead?.abort();
  summaryRead?.abort();
  directoryRead = summaryRead = null;
  children.clear();
  summaries.clear();
  cursors.clear();
  cursor = null;
  cancelChild("选择一名儿童查看授权资料。");
  view.listBusy(false);
  view.listStatus.textContent = "";
  paintRows();
}

function clear(): void {
  clearTimeout(expiry);
  organizationRead?.abort();
  organizationRead = null;
  scope = null;
  clearDirectory();
  view.clearOrganization();
  view.status.textContent = "";
}

function sessionExpired(): void {
  clear();
  view.status.textContent = "会话已失效，请通过账号入口重新登录。";
  view.retry.hidden = true;
}

function target(active: Scope, childId: string): ChildTarget {
  return { orgId: active.orgId, groupId: active.groupId, childId };
}

async function fillSummaries(active: Scope): Promise<void> {
  if (checkingChild || active.signal.aborted) return;
  summaryRead?.abort();
  const batch = new AbortController();
  summaryRead = batch;
  const signal = AbortSignal.any([batch.signal, active.signal]);
  try {
    for (const [childId, child] of children) {
      if (summaries.has(childId)) continue;
      const selected = target(active, childId);
      const denied = { kind: "denied" } as const;
      const [plan, model] = await Promise.all([
        mayReadPlan(child) ? readPart(() => readCurrentPlan(selected, signal), signal) : denied,
        mayReadProgress(child) ? readPart(() => readProfile(selected, signal), signal) : denied,
      ]);
      signal.throwIfAborted();
      summaries.set(childId, { plan, model });
      view.rowSummary(childId, plan, model);
    }
  } catch (error) {
    if (!signal.aborted && responseStatus(error) === 401) sessionExpired();
  } finally {
    if (summaryRead === batch) summaryRead = null;
  }
}

async function choose(childId: string | null, direct = false): Promise<void> {
  const active = scope;
  if (!active || (childId && !children.has(childId) && !direct)) return;
  summaryRead?.abort();
  cancelChild(childId ? "正在核对儿童档案…" : "选择一名儿童查看授权资料。");
  writeAddress({ ...address, childId });
  view.markSelected(childId);
  if (!childId) {
    void fillSummaries(active);
    return;
  }

  const selected = target(active, childId);
  const reader = new AbortController();
  const signal = AbortSignal.any([reader.signal, active.signal]);
  childRead = reader;
  checkingChild = true;
  if (children.has(childId)) {
    summaries.delete(childId);
    view.rowSummary(childId, { kind: "loading" }, { kind: "loading" });
  }
  try {
    const child = await readArchive(selected, signal);
    signal.throwIfAborted();
    const before = children.get(childId);
    children.set(childId, child);
    if (!before || before.nickname !== child.nickname) paintRows();
    view.showChild(child, selected.orgId);

    const model = readPart(() => readProfile(selected, signal), signal).then((result) => {
      signal.throwIfAborted();
      view.showProfile(result);
      return result;
    });
    const plan = readPart(() => readCurrentPlan(selected, signal), signal).then((result) => {
      signal.throwIfAborted();
      view.showPlan(result);
      return result;
    });
    const progress = readPart(() => readProgress(selected, active.period, signal), signal).then(
      (result) => {
        signal.throwIfAborted();
        view.showProgress(result);
        return result;
      },
    );
    const reports = readPart(() => readSignedReports(selected, signal), signal).then((result) => {
      signal.throwIfAborted();
      view.showReports(result, selected.orgId, childId);
      return result;
    });
    const [planReading, modelReading, ...related] = await Promise.all([
      plan,
      model,
      progress,
      reports,
    ]);
    signal.throwIfAborted();
    summaries.set(childId, { plan: planReading, model: modelReading });
    view.rowSummary(childId, planReading, modelReading);
    view.detailRetry.hidden = [planReading, modelReading, ...related].every(
      (reading) => reading.kind !== "error",
    );
  } catch (error) {
    if (signal.aborted) return;
    if (responseStatus(error) === 401) {
      sessionExpired();
      return;
    }
    if (accessDenied(error)) {
      children.delete(childId);
      summaries.delete(childId);
      paintRows();
      if (!children.size) view.listStatus.textContent = "当前范围暂无可查看的授权儿童。";
      view.clearDetails("此儿童在当前机构或班组没有可用的档案授权。");
    } else {
      view.clearDetails("暂时无法读取儿童档案，请重试。");
      view.detailRetry.hidden = false;
    }
  } finally {
    if (childRead === reader) {
      checkingChild = false;
      void fillSummaries(active);
    }
  }
}

async function loadChildren(append = false, wanted: string | null = null): Promise<void> {
  const active = scope;
  if (!active || (append && !cursor)) return;
  directoryRead?.abort();
  const reader = new AbortController();
  directoryRead = reader;
  const signal = AbortSignal.any([reader.signal, active.signal]);
  const search = view.search.value.trim();
  view.listBusy(true);
  view.listStatus.textContent = append ? "正在加载更多儿童…" : "正在读取授权儿童…";
  try {
    const page = await readChildren(
      active.orgId,
      active.groupId,
      search,
      append ? cursor : null,
      signal,
    );
    signal.throwIfAborted();
    if (page.nextCursor && cursors.has(page.nextCursor)) throw new PlanError("分页位置重复。");
    cursor = page.nextCursor;
    if (cursor) cursors.add(cursor);
    for (const child of page.children) children.set(child.childId.toLowerCase(), child);
    paintRows();
    view.listStatus.textContent = children.size
      ? ""
      : search
        ? "没有匹配的授权儿童。"
        : "当前范围暂无授权儿童。";
    if (wanted && (!search || children.has(wanted))) {
      void choose(wanted, true);
    } else {
      if (wanted) writeAddress({ ...address, childId: null });
      void fillSummaries(active);
    }
  } catch (error) {
    if (signal.aborted) return;
    if (responseStatus(error) === 401) {
      sessionExpired();
      return;
    }
    if (accessDenied(error)) {
      clearDirectory();
      view.listStatus.textContent = "当前账号无法读取此机构或班组的儿童目录。";
    } else {
      view.listStatus.textContent = "暂时无法读取授权儿童，请重试。";
    }
    view.retry.hidden = false;
  } finally {
    if (directoryRead === reader) view.listBusy(false);
  }
}

async function load(): Promise<void> {
  clear();
  view.retry.hidden = true;
  view.status.textContent = "正在核对机构权限…";
  const reader = new AbortController();
  organizationRead = reader;
  const { signal } = reader;
  try {
    address = readAddress(location.search);
    view.links(address);
    const identity = await restoreSession(signal);
    signal.throwIfAborted();
    const memberships = staffOrganizations(identity).filter(
      ({ role }) => role === "teacher" || role === "collaborator",
    );
    const requested = address.orgId ?? (memberships.length === 1 ? memberships[0]?.orgId : null);
    const member = memberships.find((item) => sameId(item.orgId, requested ?? ""));
    if (!memberships.length) throw new PlanError("当前账号没有可用的协同机构资格。", 403);
    view.organizations(
      memberships.map((item) => item.orgId),
      member?.orgId ?? null,
    );
    if (!member) {
      view.status.textContent = requested ? "当前账号无权查看指定机构。" : "请选择要查看的机构。";
      return;
    }
    const remaining =
      Math.min(Date.parse(member.expiresAt), Date.parse(identity.meta.sessionExpiresAt)) -
      Date.parse(identity.meta.serverTime);
    expiry = setTimeout(() => void load(), Math.min(Math.max(0, remaining), 2_147_483_647));

    const groupId = address.groupId ?? null;
    const org = await readOrganization(member.orgId, signal);
    signal.throwIfAborted();
    if (!view.organization(org, groupId)) {
      view.status.textContent = "当前机构范围无法查看指定班组，请重新选择。";
      return;
    }
    writeAddress({ ...address, orgId: org.orgId });
    const period = address.dates
      ? { ...address.dates, timezone: org.timezone }
      : periodFor(30, org.today, org.timezone);
    scope = { orgId: org.orgId, groupId, period, signal };
    view.showDirectory(true);
    view.status.textContent = "";
    void loadChildren(false, address.childId ?? null);
  } catch (error) {
    if (signal.aborted) return;
    if (responseStatus(error) === 401) {
      sessionExpired();
      return;
    }
    view.status.textContent = accessDenied(error)
      ? "当前账号没有此协同机构的访问权限。"
      : error instanceof PlanError
        ? error.message
        : "暂时无法打开协同工作区，请重试。";
    view.retry.hidden = false;
  }
}

view.org.addEventListener("change", () => {
  view.search.value = "";
  writeAddress({ orgId: isUuid(view.org.value) ? view.org.value : null, dates: address.dates });
  void load();
});
view.group.addEventListener("change", () => {
  view.search.value = "";
  writeAddress({ ...address, childId: null, groupId: view.group.value || null });
  void load();
});
view.picker.addEventListener("change", () => void choose(view.picker.value || null));
view.search.addEventListener("input", () => {
  clearDirectory();
  writeAddress({ ...address, childId: null });
  view.listBusy(true);
  view.listStatus.textContent = "正在读取授权儿童…";
  searchTimer = setTimeout(() => void loadChildren(), 200);
});
view.more.addEventListener("click", () => void loadChildren(true));
view.retry.addEventListener("click", () => void load());
view.detailRetry.addEventListener("click", () => void choose(address.childId ?? null, true));
window.addEventListener("popstate", () => {
  view.search.value = "";
  void load();
});
window.addEventListener("pagehide", clear);
window.addEventListener("pageshow", (event) => {
  if (event.persisted) void load();
});
window.addEventListener("focus", () => {
  if (scope && !document.hidden) void load();
});
void load();
