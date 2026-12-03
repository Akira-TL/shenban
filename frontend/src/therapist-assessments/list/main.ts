import { PlanError } from "../../plans/api.ts";
import { control, statusText } from "../../plans/navigation.ts";
import { scaleMayHaveChanged, stateConflict } from "../actions.ts";
import { listAssessments, listScales, readAssessment } from "../api.ts";
import { CancelDialog } from "../cancel-dialog.ts";
import { isAssessmentStatus } from "../contracts.ts";
import type { Assessment, AssessmentType, ScaleOption } from "../contracts.ts";
import { assessmentTaskPath, mountWorkspace } from "../workspace.ts";
import type { AssessmentContext } from "../workspace.ts";
import { CreateDialog } from "./create-dialog.ts";
import { assessmentRow, scaleCards } from "./view.ts";

const section = control("assessment-list", HTMLElement);
const tabs = Array.from(
  section.querySelectorAll<HTMLButtonElement>("button[data-assessment-view]"),
);
const title = control("assessment-view-title", HTMLElement);
const statusFilter = control("assessment-status-filter", HTMLLabelElement);
const filter = control("assessment-filter", HTMLSelectElement);
const createButton = control("assessment-create", HTMLButtonElement);
const feedback = control("assessment-list-feedback", HTMLElement);
const status = control("assessment-list-status", HTMLElement);
const table = control("assessment-table-panel", HTMLElement);
const rows = control("assessment-rows", HTMLElement);
const empty = control("assessment-empty", HTMLElement);
const plans = control("assessment-scale-plans", HTMLElement);
const retry = control("assessment-list-retry", HTMLButtonElement);
const more = control("assessment-more", HTMLButtonElement);
const create = new CreateDialog();
const cancel = new CancelDialog();

type View = "tasks" | "scales" | "records";

let context: AssessmentContext | null = null;
let view: View = "tasks";
let items = new Map<string, Assessment>();
let cursor: string | null = null;
const pageCursors = new Set<string>();
let catalog: readonly ScaleOption[] | null = null;
let catalogError = "";
let listError = "";
let read: AbortController | null = null;
let scaleRead: AbortController | null = null;
let loading = false;
let loadingScales = false;
let retryAppend = false;
let saving = false;

function clear(): void {
  context = null;
  read?.abort();
  read = null;
  scaleRead?.abort();
  scaleRead = null;
  loading = false;
  loadingScales = false;
  retryAppend = false;
  saving = false;
  catalog = null;
  catalogError = "";
  listError = "";
  items.clear();
  pageCursors.clear();
  cursor = null;
  view = "tasks";
  filter.value = "";
  rows.replaceChildren();
  plans.replaceChildren();
  feedback.textContent = "";
  status.textContent = "";
  create.dismiss();
  create.setScales(null);
  cancel.dismiss();
  section.hidden = true;
}

function updateControls(): void {
  for (const tab of tabs) {
    tab.setAttribute("aria-pressed", String(tab.dataset.assessmentView === view));
    tab.disabled = saving;
  }
  statusFilter.hidden = view !== "tasks";
  filter.disabled = saving;
  createButton.disabled = saving;
  more.disabled = loading || saving;
  retry.disabled = loading || saving;
  for (const action of section.querySelectorAll<HTMLButtonElement>(
    "button[data-assessment-action]",
  )) {
    action.disabled = saving;
  }
}

function render(): void {
  const current = context;
  if (!current) return;
  const inPlans = view === "scales";
  const inRecords = view === "records";
  title.textContent = inPlans ? "适用量表" : inRecords ? "已完成评估" : "能力评估";
  table.hidden = inPlans || items.size === 0;
  empty.hidden = inPlans || items.size > 0 || loading || !!listError;
  empty.textContent = cursor
    ? "本页暂无符合筛选条件的评估，可继续加载。"
    : inRecords
      ? "暂无已完成的评估记录。"
      : "暂无符合条件的评估任务。";
  plans.hidden = !inPlans || catalog === null;
  more.hidden = inPlans || cursor === null || !!listError;
  retry.hidden = !(catalogError || listError);
  status.textContent =
    listError ||
    catalogError ||
    (inPlans && catalog === null ? "正在读取适用量表…" : loading ? "正在读取评估任务…" : "");
  if (inPlans) {
    plans.replaceChildren(...(catalog === null ? [] : scaleCards(catalog, openCreate)));
  } else {
    const activeVersions = new Set(
      loadingScales ? [] : catalog?.map((scale) => scale.scaleVersionId.toLowerCase()),
    );
    rows.replaceChildren(
      ...Array.from(items.values(), (task) =>
        assessmentRow(
          task,
          current.child.nickname,
          activeVersions.has(task.scaleVersionId.toLowerCase()),
          {
            begin: (selected, action) => void begin(selected, action),
            cancel: openCancel,
          },
        ),
      ),
    );
  }
  updateControls();
}

async function loadPage(append = false): Promise<void> {
  const current = context;
  if (!current || view === "scales" || (append && (!cursor || loading))) return;
  read?.abort();
  const request = new AbortController();
  read = request;
  const signal = AbortSignal.any([current.signal, request.signal]);
  const selected = view === "records" ? "completed" : filter.value;
  const filterStatus = isAssessmentStatus(selected) ? selected : null;
  const previous = append ? cursor : null;
  if (!append) {
    items.clear();
    pageCursors.clear();
    cursor = null;
  }
  loading = true;
  retryAppend = false;
  listError = "";
  render();
  try {
    const result = await listAssessments(current.scope, filterStatus, previous, signal);
    if (signal.aborted) return;
    if (result.nextCursor && pageCursors.has(result.nextCursor)) {
      throw new PlanError("无法继续读取评估列表，请重新读取。");
    }
    for (const task of result.assessments) {
      if (filterStatus === "completed" || task.status !== "completed")
        items.set(task.assessmentId, task);
    }
    cursor = result.nextCursor;
    if (cursor) pageCursors.add(cursor);
  } catch (error) {
    if (!signal.aborted && !current.rejectAccess(error)) {
      listError = statusText(error);
      retryAppend = append;
    }
  } finally {
    if (!signal.aborted) {
      loading = false;
      render();
    }
  }
}

async function loadScales(): Promise<void> {
  const current = context;
  if (!current) return;
  scaleRead?.abort();
  const request = new AbortController();
  scaleRead = request;
  const signal = AbortSignal.any([current.signal, request.signal]);
  catalogError = "";
  loadingScales = true;
  render();
  try {
    const result = await listScales(current.scope, signal);
    if (!signal.aborted) catalog = result;
  } catch (error) {
    if (signal.aborted || current.rejectAccess(error)) return;
    catalog = null;
    catalogError = statusText(error);
  } finally {
    if (!signal.aborted) {
      loadingScales = false;
      create.setScales(catalog, catalogError);
      render();
    }
  }
}

function showView(next: View): void {
  view = next;
  read?.abort();
  loading = false;
  listError = "";
  if (next === "scales") render();
  else void loadPage();
}

function refresh(): void {
  if (listError && view !== "scales") void loadPage(retryAppend);
  if (catalog === null || catalogError) void loadScales();
}

async function begin(task: Assessment, action: "start" | "resume" | "open"): Promise<void> {
  const current = context;
  if (!current || saving) return;
  saving = true;
  updateControls();
  feedback.textContent = action === "open" ? "正在核对任务状态…" : "正在提交评估状态…";
  try {
    if (action === "open") await current.actions.reopen(task);
    else await current.actions.change(task, action);
    if (!current.signal.aborted)
      location.assign(assessmentTaskPath(current.scope, task.assessmentId));
  } catch (error) {
    if (current.signal.aborted) return;
    if (stateConflict(error) || scaleMayHaveChanged(error)) {
      void loadScales();
      void loadPage();
    } else if (current.rejectAccess(error)) {
      return;
    }
    feedback.textContent = statusText(error);
  } finally {
    if (!current.signal.aborted) {
      saving = false;
      updateControls();
    }
  }
}

function openCreate(type?: AssessmentType): void {
  const current = context;
  if (!current || saving) return;
  create.open(
    current.child.nickname,
    async (body) => {
      try {
        await current.actions.create(body);
        if (current.signal.aborted) return;
        feedback.textContent = "已创建评估任务。";
        filter.value = "";
        showView("tasks");
      } catch (error) {
        if (!current.signal.aborted) {
          if (scaleMayHaveChanged(error)) {
            void loadScales();
            if (view !== "scales") void loadPage();
          } else current.rejectAccess(error);
        }
        throw error;
      }
    },
    type,
  );
}

function openCancel(task: Assessment): void {
  const current = context;
  if (!current || saving) return;
  cancel.open(task, current.child.nickname, async (selected, reason) => {
    try {
      await current.actions.change(selected, "cancel", reason);
      if (current.signal.aborted) return;
      feedback.textContent = "评估任务已取消。";
      void loadPage();
    } catch (error) {
      if (current.signal.aborted || current.rejectAccess(error)) throw error;
      if (stateConflict(error)) {
        feedback.textContent = statusText(error);
        void loadPage();
        try {
          const detail = await readAssessment(current.scope, selected.assessmentId, current.signal);
          if (!current.signal.aborted) cancel.sync(detail.assessment);
        } catch (readError) {
          if (!current.signal.aborted) current.rejectAccess(readError);
        }
      }
      throw error;
    }
  });
}

for (const tab of tabs) {
  tab.addEventListener("click", () => {
    const next = tab.dataset.assessmentView;
    if (next === "tasks" || next === "scales" || next === "records") showView(next);
  });
}
filter.addEventListener("change", () => void loadPage());
createButton.addEventListener("click", () => openCreate());
retry.addEventListener("click", refresh);
more.addEventListener("click", () => void loadPage(true));

mountWorkspace("list", {
  clear,
  show(current) {
    context = current;
    section.hidden = false;
    void loadPage();
    void loadScales();
  },
});
