import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/duotone/style.css";
import "../../plans/style.css";
import "../shared.css";
import "./style.css";
import { restoreSession } from "../../account/api.ts";
import type { IdentityResponse } from "../../account/contracts.ts";
import { isUuid, sameId } from "../../grants/api/primitives.ts";
import { listPlans, PlanError } from "../../plans/api.ts";
import type { ChildSummary } from "../../plans/contracts.ts";
import { control, statusText } from "../../plans/navigation.ts";
import {
  accessDenied,
  readArchive,
  readChildren,
  readOrganization,
  responseStatus,
  staffOrganizations,
} from "../children/api.ts";
import {
  childrenPath,
  overviewPath,
  readAddress,
  type ChildrenAddress,
} from "../children/routes.ts";
import {
  historyPage,
  preview,
  resume,
  submit,
  type Detail,
  type OperationBody,
  type Summary,
} from "./api.ts";
import { BatchReader, hasAutomaticWork, matchesScope, retainTargets } from "./batch-reader.ts";
import { TemplateEditor } from "./template-editor.ts";
import { BatchView, type Dialogue } from "./view.ts";

const page = "/collaboration/batches";
const checkingBatch = "暂时无法核对批次回执，稍后会重新读取当前批次。";
const manualBatchRefresh = "暂时无法核对批次回执，请手动刷新结果。";
const changedBatch = "批次回执已变化，请关闭窗口后重新选择。";

interface Address extends ChildrenAddress {
  readonly batchId?: string | null;
}

interface Context {
  readonly orgId: string;
  readonly groupId: string | null;
  readonly csrf: string;
  readonly write: boolean;
  readonly identity: IdentityResponse;
  readonly signal: AbortSignal;
}

interface Submission {
  readonly path: string;
  readonly body: OperationBody;
  readonly key: string;
  readonly batchId?: string;
}

const view = new BatchView();
const templates = new TemplateEditor(refreshButtons, failure);
const children = new Map<string, ChildSummary>();
const history = new Map<string, Summary>();
const selectedTargets = new Set<string>();
const retryTargets = new Set<string>();
const withdrawTargets = new Set<string>();
let address: Address = { orgId: null };
let loading: AbortController | null = null;
let readingTemplate: AbortController | null = null;
let expiry: ReturnType<typeof setTimeout> | undefined;
let active: Context | null = null;
let childCursor: string | null = null;
let historyCursor: string | null = null;
let batch: Detail | null = null;
let dialogue: Dialogue | null = null;
let submission: Submission | null = null;
let working = false;
const batchReader = new BatchReader<Context>(viewingBatch, applyBatch, failedBatchRead);

function readLocation(): Address {
  const values = new URLSearchParams(location.search).getAll("batchId");
  const [batchId] = values;
  if (values.length && (values.length !== 1 || !isUuid(batchId))) {
    throw new PlanError("链接中的批次编号无效。", 422);
  }
  return { ...readAddress(location.search), batchId: batchId?.toLowerCase() };
}

function setAddress(next: Address, write = true): void {
  address = next;
  const query = new URLSearchParams();
  if (next.orgId) query.set("orgId", next.orgId);
  if (next.groupId) query.set("groupId", next.groupId);
  if (next.childId) query.set("childId", next.childId);
  if (next.batchId) query.set("batchId", next.batchId);
  if (next.dates) {
    query.set("start", next.dates.start);
    query.set("end", next.dates.end);
  }
  const path = query.size ? `${page}?${query}` : page;
  if (write && path !== `${location.pathname}${location.search}`)
    window.history.replaceState(null, "", path);
  control("batches-nav", HTMLAnchorElement).href = path;
  control("batches-account", HTMLAnchorElement).href =
    `/account?${new URLSearchParams({ next: path })}`;
  control("batches-children", HTMLAnchorElement).href = childrenPath(next);
  for (const link of document.querySelectorAll<HTMLAnchorElement>("[data-overview]"))
    link.href = overviewPath(next);
}

function refreshButtons(): void {
  const busy = working || templates.busy;
  templates.setLocked(working || submission !== null || dialogue !== null);
  const available = Boolean(active?.write && !busy && !submission);
  const pending = batch?.operations.some((item) => item.pending);
  view.preview.disabled = !available || !templates.canPreview;
  control("batches-template-reminder", HTMLElement).hidden = !active?.write || !templates.needsSave;
  view.retry.disabled = !available || !batch || Boolean(pending) || retryTargets.size === 0;
  view.withdraw.disabled = !available || !batch || Boolean(pending) || withdrawTargets.size === 0;
  view.setResumeDisabled(!available || dialogue !== null);
  view.refreshResult.disabled = working;
  view.org.disabled = busy;
  view.group.disabled = busy || active === null;
  view.templateChild.disabled = busy || children.size === 0;
  view.targetField.disabled = working;
  const currentBatch = batch;
  const confirmBatch = dialogue && dialogue.kind !== "publish" ? dialogue.batch : null;
  const staleBatch =
    confirmBatch &&
    (!currentBatch ||
      currentBatch.batchId !== confirmBatch.batchId ||
      currentBatch.revision !== confirmBatch.revision);
  view.dialogConfirm.disabled = working || Boolean(staleBatch);
  if (staleBatch) view.dialogMessage.textContent = currentBatch ? changedBatch : checkingBatch;
  else if (
    [checkingBatch, manualBatchRefresh, changedBatch].includes(view.dialogMessage.textContent ?? "")
  ) {
    view.dialogMessage.textContent = "";
  }
  view.resend.hidden = !submission || working;
}

function closeDialogue(): void {
  dialogue = null;
  if (view.dialog.open) view.dialog.close();
  view.dialogMessage.textContent = "";
  control("batches-dialog-body", HTMLElement).replaceChildren();
  view.dialogReason.value = view.dialogDate.value = "";
  refreshButtons();
}

function clear(): void {
  loading?.abort();
  readingTemplate?.abort();
  batchReader.cancel();
  clearTimeout(expiry);
  active = null;
  children.clear();
  history.clear();
  selectedTargets.clear();
  retryTargets.clear();
  withdrawTargets.clear();
  childCursor = historyCursor = null;
  templates.clear();
  batch = null;
  working = false;
  submission = null;
  view.context.textContent = "";
  view.scope.hidden = view.content.hidden = view.detail.hidden = true;
  view.moreChildren.hidden = view.moreHistory.hidden = view.reload.hidden = true;
  view.templateChild.replaceChildren();
  view.showTargets([], selectedTargets, false, refreshButtons);
  view.targetCount(0);
  view.showHistory([], null, (id) => void openBatch(id));
  view.clearResult("");
  closeDialogue();
  refreshButtons();
}

function failure(error: unknown): void {
  if (responseStatus(error) === 401) {
    clear();
    view.message.textContent = "会话已失效，请重新登录。";
    return;
  }
  view.message.textContent = statusText(error);
  view.reload.hidden = false;
}

function showDirectory(): void {
  const templateOptions = [...children.values()].filter(
    ({ scopes }) => scopes?.includes("plan.read") || scopes?.includes("plan.write"),
  );
  view.templateChild.replaceChildren(
    new Option("选择模板儿童", ""),
    ...templateOptions.map((child) => new Option(child.nickname, child.childId.toLowerCase())),
  );
  view.templateChild.value = address.childId ?? "";
  view.showTargets([...children.values()], selectedTargets, active?.write ?? false, () => {
    view.targetCount(selectedTargets.size);
    refreshButtons();
  });
  view.directoryMessage.textContent = children.size ? "" : "当前范围暂无授权儿童。";
  view.moreChildren.hidden = childCursor === null;
  refreshButtons();
}

async function loadChildren(context: Context, append = false): Promise<void> {
  view.moreChildren.disabled = true;
  view.directoryMessage.textContent = "正在读取授权儿童…";
  try {
    const cursor = append ? childCursor : null;
    const result = await readChildren(context.orgId, context.groupId, "", cursor, context.signal);
    context.signal.throwIfAborted();
    if (cursor && result.nextCursor === cursor)
      throw new PlanError("儿童目录返回了重复的分页位置。");
    for (const child of result.children) children.set(child.childId.toLowerCase(), child);
    childCursor = result.nextCursor;
    if (!append && address.childId && !children.has(address.childId)) {
      const child = await readArchive(
        { orgId: context.orgId, groupId: context.groupId, childId: address.childId },
        context.signal,
      ).catch((error: unknown) => {
        if ([403, 404].includes(responseStatus(error))) return null;
        throw error;
      });
      context.signal.throwIfAborted();
      if (child) children.set(child.childId.toLowerCase(), child);
      else templates.message.textContent = "链接中的儿童在当前范围不可访问。";
    }
    showDirectory();
    if (!append && view.templateChild.value) void loadTemplate(view.templateChild.value, false);
  } catch (error) {
    if (!context.signal.aborted) {
      view.directoryMessage.textContent = statusText(error);
      failure(error);
    }
  } finally {
    if (active === context) view.moreChildren.disabled = false;
  }
}

async function loadTemplate(childId: string, update = true, preferred?: string): Promise<void> {
  const context = active;
  if (!context) return;
  readingTemplate?.abort();
  const reader = new AbortController();
  readingTemplate = reader;
  const signal = AbortSignal.any([reader.signal, context.signal]);
  if (update) setAddress({ ...address, childId: childId || null });
  templates.clear();
  templates.message.textContent = childId ? "正在读取真实计划版本…" : "请选择模板儿童。";
  refreshButtons();
  if (!childId) return;
  try {
    const child = await readArchive(
      { childId, orgId: context.orgId, groupId: context.groupId },
      signal,
    );
    const response = await listPlans({ childId, organizationId: context.orgId }, signal);
    signal.throwIfAborted();
    templates.bind({ ...context, childId, age: child.ageYears, signal }, response, preferred);
  } catch (error) {
    if (!signal.aborted) {
      templates.message.textContent = statusText(error);
      if (responseStatus(error) === 401) failure(error);
    }
  }
}

async function loadHistory(context: Context, append = false): Promise<void> {
  view.moreHistory.disabled = true;
  view.historyMessage.textContent = "正在读取批次历史…";
  try {
    const position = append ? historyCursor : null;
    const result = await historyPage(context.orgId, context.groupId, position, context.signal);
    context.signal.throwIfAborted();
    if (!append) history.clear();
    for (const item of result.batches) history.set(item.batchId, item);
    historyCursor = result.next;
    view.showHistory([...history.values()], address.batchId ?? null, (id) => void openBatch(id));
    view.historyMessage.textContent = history.size ? "" : "当前范围暂无已提交的批次。";
    view.moreHistory.hidden = historyCursor === null;
  } catch (error) {
    if (!context.signal.aborted) {
      view.historyMessage.textContent = statusText(error);
      if (responseStatus(error) === 401) failure(error);
    }
  } finally {
    if (active === context) view.moreHistory.disabled = false;
  }
}

function viewingBatch(context: Context, batchId: string): boolean {
  return active === context && !context.signal.aborted && sameId(address.batchId ?? "", batchId);
}

function applyBatch(context: Context, value: Detail): void {
  if (JSON.stringify(batch) === JSON.stringify(value)) return;
  batch = value;
  retainTargets(retryTargets, value, "retry");
  retainTargets(withdrawTargets, value, "withdraw");
  const action = dialogue;
  if (action && action.kind !== "publish" && sameId(action.batch.batchId, value.batchId)) {
    const selected = action.kind === "withdraw" ? withdrawTargets : retryTargets;
    if (
      action.ids.some((id) => !selected.has(id)) ||
      (action.kind !== "withdraw" && value.templateSnapshot === null)
    ) {
      closeDialogue();
      view.message.textContent = "当前可操作的对象或模板已变化，请核对最新回执后重新选择。";
    }
  }
  view.showBatch(
    value,
    retryTargets,
    withdrawTargets,
    context.write,
    refreshButtons,
    (id) => void continueBatch(value.batchId, id),
  );
  refreshButtons();
}

function failedBatchRead(error: unknown, retrying: boolean): void {
  batch = null;
  refreshButtons();
  const status = responseStatus(error);
  if (status === 401) return failure(error);
  if (accessDenied(error)) {
    retryTargets.clear();
    withdrawTargets.clear();
    if (dialogue && dialogue.kind !== "publish") closeDialogue();
  }
  const message = retrying
    ? checkingBatch
    : status === 0 || status >= 500
      ? manualBatchRefresh
      : statusText(error);
  view.clearResult(message);
  if (dialogue && dialogue.kind !== "publish") view.dialogMessage.textContent = message;
}

async function openBatch(batchId: string, replace = true, retryRead = false): Promise<void> {
  const context = active;
  if (!context || (!replace && !viewingBatch(context, batchId))) return;
  const follow =
    replace ||
    retryRead ||
    (batch !== null && sameId(batch.batchId, batchId) && hasAutomaticWork(batch));
  if (replace) {
    if (dialogue && dialogue.kind !== "publish" && !sameId(dialogue.batch.batchId, batchId))
      closeDialogue();
    batch = null;
    retryTargets.clear();
    withdrawTargets.clear();
    setAddress({ ...address, batchId });
    view.showHistory([...history.values()], batchId, (id) => void openBatch(id));
    view.detail.hidden = false;
    view.clearResult("正在核对批次回执…");
    refreshButtons();
  }
  await batchReader.read(context, batchId, follow);
}

async function load(): Promise<void> {
  clear();
  const root = new AbortController();
  loading = root;
  const { signal } = root;
  view.message.textContent = "正在核对机构授权…";
  try {
    setAddress(readLocation(), false);
    const session = await restoreSession(signal);
    signal.throwIfAborted();
    const members = staffOrganizations(session).filter(
      (item) => item.actions.includes("plan.read") || item.actions.includes("plan.write"),
    );
    if (!members.length) throw new PlanError("当前账号没有可用的机构计划权限。", 403);
    const requested = address.orgId ?? (members.length === 1 ? members[0]?.orgId : undefined);
    const member = members.find((entry) => sameId(entry.orgId, requested ?? ""));
    view.org.replaceChildren(
      new Option("选择机构", ""),
      ...members.map((item) => new Option(`机构 · ${item.orgId.slice(-8)}`, item.orgId)),
    );
    view.org.value = member?.orgId ?? "";
    view.group.replaceChildren();
    view.scope.hidden = false;
    if (!member) {
      view.message.textContent = requested ? "当前账号无权访问指定机构。" : "请选择机构。";
      return;
    }
    const now = Date.parse(session.meta.serverTime);
    const remaining =
      Math.min(Date.parse(session.meta.sessionExpiresAt), Date.parse(member.expiresAt)) - now;
    expiry = setTimeout(() => void load(), Math.min(2_147_483_647, Math.max(0, remaining)));
    const org = await readOrganization(member.orgId, signal);
    signal.throwIfAborted();
    const name = view.org.selectedOptions[0];
    if (name) name.textContent = org.name;
    const groupId = address.groupId ?? null;
    const group = org.groups.find((item) => sameId(item.groupId, groupId ?? ""));
    view.group.replaceChildren(
      new Option("全部班组", ""),
      ...org.groups.map((item) => new Option(item.name, item.groupId.toLowerCase())),
    );
    if (groupId && !group) view.group.append(new Option("指定班组不可访问", groupId));
    view.group.disabled = false;
    view.group.value = groupId ?? "";
    view.context.textContent = group ? `${org.name} · ${group.name}` : org.name;
    if (groupId && !group) {
      view.message.textContent = "当前机构无法访问指定班组，请重新选择。";
      return;
    }
    const context: Context = {
      orgId: org.orgId,
      groupId,
      csrf: session.meta.csrfToken,
      write: member.actions.includes("plan.write"),
      identity: session,
      signal,
    };
    active = context;
    setAddress({ ...address, orgId: org.orgId });
    view.content.hidden = false;
    view.message.textContent = "";
    templates.message.textContent = "请选择模板儿童。";
    void loadChildren(context);
    void loadHistory(context);
    if (address.batchId) void openBatch(address.batchId);
  } catch (error) {
    if (!signal.aborted) failure(error);
  }
}

function instant(input: HTMLInputElement): string | null {
  if (!input.value) return null;
  const date = new Date(input.value);
  if (!Number.isFinite(date.getTime())) throw new PlanError("请选择有效的生效时间。", 422);
  return date.toISOString();
}

function showDialogue(next: Dialogue): void {
  dialogue = next;
  view.showDialogue(next);
  refreshButtons();
}

async function preparePublish(): Promise<void> {
  const context = active;
  const template = templates.plan;
  if (!context?.write || working || submission || !template || !templates.canPreview) return;
  if (!selectedTargets.size) {
    view.message.textContent = "请至少选择一位儿童。";
    return;
  }
  const when = instant(view.effective);
  if (!when) return;
  working = true;
  refreshButtons();
  try {
    const value = await preview(
      context,
      {
        templatePlanVersionId: template.planVersionId,
        targetChildIds: [...selectedTargets].sort(),
        groupId: context.groupId,
        effectiveAt: when,
      },
      crypto.randomUUID(),
    );
    context.signal.throwIfAborted();
    if (!templates.matches(value.template)) {
      view.message.textContent = "模板已更新，请核对当前版本后重新预览。";
      void loadTemplate(template.childId, false, template.planVersionId);
      return;
    }
    showDialogue({ kind: "publish", preview: value });
    view.message.textContent = "";
  } catch (error) {
    if (!context.signal.aborted) failure(error);
  } finally {
    if (active === context) {
      working = false;
      refreshButtons();
    }
  }
}

async function send(original: Submission): Promise<void> {
  const context = active;
  if (!context?.write || working || templates.busy) return;
  submission = original;
  working = true;
  refreshButtons();
  try {
    const result = await submit(context, original.path, original.body, original.key);
    context.signal.throwIfAborted();
    if (original.batchId && !sameId(result.batchId, original.batchId))
      throw new PlanError("受理回执与原批次不一致。");
    closeDialogue();
    selectedTargets.clear();
    showDirectory();
    view.targetCount(0);
    submission = null;
    if (!original.batchId || viewingBatch(context, original.batchId)) {
      view.message.textContent = "请求已受理，逐儿童回执会随实际处理更新。";
      void openBatch(result.batchId);
    } else {
      view.message.textContent = "原批次请求已受理，可从批次历史查看回执。";
    }
    void loadHistory(context);
  } catch (error) {
    if (context.signal.aborted) return;
    const status = responseStatus(error);
    if (status === 0 || status >= 500) {
      closeDialogue();
      view.message.textContent = "提交结果待核对，可使用原提交编号重试。";
    } else {
      submission = null;
      if (status === 401) failure(error);
      else if (
        original.path === "/plan-batches" &&
        error instanceof PlanError &&
        error.code === "PLAN_PREVIEW_CHANGED"
      ) {
        const template = templates.plan;
        closeDialogue();
        view.message.textContent = "原预览已失效，请核对最新模板和分发条件后重新预览。";
        if (template) void loadTemplate(template.childId, false, template.planVersionId);
      } else if (original.batchId && original.path.endsWith("/retry") && status === 409) {
        if (viewingBatch(context, original.batchId)) {
          closeDialogue();
          view.message.textContent = "当前批次已变化，请核对回执后重新预览失败项。";
          void openBatch(original.batchId, false);
        }
      } else if (view.dialog.open) view.dialogMessage.textContent = statusText(error);
      else failure(error);
    }
  } finally {
    if (active === context) {
      working = false;
      refreshButtons();
    }
  }
}

async function confirm(): Promise<void> {
  const context = active;
  const action = dialogue;
  if (!context?.write || !action || working || submission || view.dialogConfirm.disabled) return;
  if (action.kind !== "publish") {
    const batchId = action.batch.batchId;
    if (!viewingBatch(context, batchId) || !matchesScope(context, action.batch)) return;
    working = true;
    refreshButtons();
    try {
      await batchReader.read(context, batchId, hasAutomaticWork(action.batch));
    } finally {
      if (active === context) {
        working = false;
        refreshButtons();
      }
    }
    if (dialogue !== action || !viewingBatch(context, batchId) || view.dialogConfirm.disabled)
      return;
  }
  if (action.kind === "retry-date") {
    const effectiveAt = instant(view.dialogDate);
    if (!effectiveAt) return;
    working = true;
    refreshButtons();
    try {
      const value = await preview(
        context,
        {
          childIds: action.ids,
          expectedRevision: action.batch.revision,
          effectiveAt,
        },
        crypto.randomUUID(),
        action.batch.batchId,
      );
      context.signal.throwIfAborted();
      if (dialogue !== action || !viewingBatch(context, action.batch.batchId)) return;
      if (
        !batch ||
        !sameId(batch.batchId, action.batch.batchId) ||
        batch.revision !== action.batch.revision
      )
        return;
      const templateId = action.batch.templateSnapshot?.planVersionId;
      if (
        value.groupId !== action.batch.groupId ||
        (templateId && !sameId(value.template.planVersionId, templateId))
      )
        throw new PlanError("重试预览与原批次的班组或模板不一致。");
      showDialogue({ ...action, kind: "retry", preview: value });
    } catch (error) {
      if (!context.signal.aborted) {
        const status = responseStatus(error);
        if (status === 401) failure(error);
        else if (dialogue === action && viewingBatch(context, action.batch.batchId)) {
          view.dialogMessage.textContent = statusText(error);
          if (status === 409) void openBatch(action.batch.batchId, false);
        }
      }
    } finally {
      if (active === context) {
        working = false;
        refreshButtons();
      }
    }
    return;
  }
  const key = crypto.randomUUID();
  if (action.kind === "publish") {
    const value = action.preview;
    if (!templates.canPreview || !templates.matches(value.template)) {
      closeDialogue();
      view.message.textContent = "模板已变化，请重新预览分发。";
      return;
    }
    await send({
      path: "/plan-batches",
      key,
      body: {
        templatePlanVersionId: value.template.planVersionId,
        groupId: value.groupId,
        targetChildIds: value.targets.map((item) => item.childId),
        expectedRevisions: value.expectedRevisions,
        effectiveAt: value.effectiveAt,
        previewHash: value.previewHash,
      },
    });
    return;
  }
  const common = { childIds: action.ids, expectedRevision: action.batch.revision };
  const batchId = action.batch.batchId;
  const path = `/plan-batches/${batchId}/${action.kind}`;
  if (action.kind === "retry") {
    await send({
      path,
      key,
      batchId,
      body: { ...common, previewHash: action.preview.previewHash },
    });
  } else {
    const reason = view.dialogReason.value.trim();
    if (!reason) {
      view.dialogMessage.textContent = "请填写撤回原因。";
      return;
    }
    await send({
      path,
      key,
      batchId,
      body: { ...common, reason, effectiveAt: instant(view.dialogDate) },
    });
  }
}

async function continueBatch(batchId: string, operationId: string): Promise<void> {
  const context = active;
  const current = batch;
  if (
    !context?.write ||
    !current ||
    working ||
    templates.busy ||
    submission ||
    dialogue ||
    !viewingBatch(context, batchId) ||
    !sameId(current.batchId, batchId) ||
    !matchesScope(context, current) ||
    !current.operations.some(
      (operation) =>
        sameId(operation.batchOperationId, operationId) &&
        operation.dispatchState === "requires_resume",
    )
  )
    return;
  working = true;
  refreshButtons();
  try {
    await resume(context, batchId, operationId);
    if (viewingBatch(context, batchId)) await openBatch(batchId, false, true);
  } catch (error) {
    if (context.signal.aborted) return;
    const status = responseStatus(error);
    if (status === 401) {
      failure(error);
      return;
    }
    if (!viewingBatch(context, batchId)) return;
    if (status === 403 || status === 404) {
      batchReader.cancel();
      batch = null;
      retryTargets.clear();
      withdrawTargets.clear();
      view.clearResult(statusText(error));
    }
    failure(error);
    if (status === 0 || status === 409 || status >= 500) await openBatch(batchId, false, true);
  } finally {
    if (active === context) {
      working = false;
      refreshButtons();
    }
  }
}

view.org.addEventListener("change", () => {
  if (!templates.confirmLeave()) {
    view.org.value = address.orgId ?? "";
    return;
  }
  setAddress({ orgId: view.org.value || null, dates: address.dates });
  void load();
});
view.group.addEventListener("change", () => {
  if (!templates.confirmLeave()) {
    view.group.value = address.groupId ?? "";
    return;
  }
  setAddress({ ...address, groupId: view.group.value || null, childId: null, batchId: null });
  void load();
});
view.templateChild.addEventListener("change", () => {
  if (templates.confirmLeave()) void loadTemplate(view.templateChild.value);
  else view.templateChild.value = address.childId ?? "";
});
view.moreChildren.addEventListener("click", () => {
  if (active && childCursor) void loadChildren(active, true);
});
view.moreHistory.addEventListener("click", () => {
  if (active && historyCursor) void loadHistory(active, true);
});
view.reload.addEventListener("click", () => {
  if (templates.confirmLeave()) void load();
});
view.resend.addEventListener("click", () => {
  if (submission) void send(submission);
});
view.refreshResult.addEventListener("click", () => {
  if (address.batchId) void openBatch(address.batchId, false);
});
control("batches-start", HTMLFormElement).addEventListener("submit", (event) => {
  event.preventDefault();
  void preparePublish().catch(failure);
});
view.retry.addEventListener("click", () => {
  if (batch && retryTargets.size)
    showDialogue({ kind: "retry-date", batch, ids: [...retryTargets] });
});
view.withdraw.addEventListener("click", () => {
  if (batch && withdrawTargets.size)
    showDialogue({ kind: "withdraw", batch, ids: [...withdrawTargets] });
});
control("batches-dialog-form", HTMLFormElement).addEventListener("submit", (event) => {
  event.preventDefault();
  void confirm().catch((error: unknown) => {
    view.dialogMessage.textContent = statusText(error);
  });
});
control("batches-dialog-cancel", HTMLButtonElement).addEventListener("click", () => {
  if (!working) closeDialogue();
});
view.dialog.addEventListener("cancel", (event) => {
  event.preventDefault();
  if (!working) closeDialogue();
});
window.addEventListener("pagehide", clear);
window.addEventListener("beforeunload", (event) => {
  if (!templates.hasLocalChanges) return;
  event.preventDefault();
  event.returnValue = "";
});
window.addEventListener("pageshow", (event) => {
  if (event.persisted) void load();
});
window.addEventListener("popstate", () => {
  if (templates.confirmLeave()) void load();
  else setAddress(address);
});
window.addEventListener("focus", () => {
  if (active && address.batchId && !working && !view.dialog.open)
    void openBatch(address.batchId, false);
});
void load();
