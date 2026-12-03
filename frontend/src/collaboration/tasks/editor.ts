import { roleNames } from "../../account/contracts.ts";
import { isUuid } from "../../grants/api/primitives.ts";
import { PlanError } from "../../plans/api.ts";
import { isDay } from "../../plans/contracts.ts";
import { control, statusText } from "../../plans/navigation.ts";
import {
  createTask,
  isStatus,
  readAssignees,
  readChildren,
  readHistory,
  readTask,
  statusLabels,
  updateTask,
} from "./api.ts";
import type { TaskIntent } from "./routes.ts";
import type {
  Change,
  Collaboration,
  Context,
  Create,
  Scope,
  State,
  Status,
  Update,
} from "./api.ts";

const ui = {
  dialog: control("tasks-dialog", HTMLDialogElement),
  heading: control("tasks-dialog-heading", HTMLHeadingElement),
  context: control("tasks-dialog-context", HTMLParagraphElement),
  notice: control("tasks-dialog-status", HTMLParagraphElement),
  close: control("tasks-close-dialog", HTMLButtonElement),
  detail: control("tasks-detail", HTMLDivElement),
  form: control("tasks-form", HTMLFormElement),
  titleField: control("tasks-title-field", HTMLLabelElement),
  title: control("tasks-title", HTMLInputElement),
  childField: control("tasks-child-field", HTMLDivElement),
  child: control("tasks-child", HTMLSelectElement),
  moreChildren: control("tasks-more-children", HTMLButtonElement),
  owner: control("tasks-owner", HTMLSelectElement),
  moreOwners: control("tasks-more-owners", HTMLButtonElement),
  ownerNotice: control("tasks-owner-status", HTMLParagraphElement),
  deadline: control("tasks-deadline", HTMLInputElement),
  noteField: control("tasks-note-field", HTMLLabelElement),
  noteLabel: control("tasks-note-label", HTMLSpanElement),
  note: control("tasks-note", HTMLTextAreaElement),
  updateFields: control("tasks-update-fields", HTMLDivElement),
  status: control("tasks-status", HTMLSelectElement),
  resultField: control("tasks-result-field", HTMLLabelElement),
  result: control("tasks-result", HTMLTextAreaElement),
  reason: control("tasks-reason", HTMLTextAreaElement),
  save: control("tasks-save", HTMLButtonElement),
  sync: control("tasks-sync-revision", HTMLButtonElement),
  historySection: control("tasks-history-section", HTMLElement),
  history: control("tasks-history", HTMLOListElement),
  historyNotice: control("tasks-history-status", HTMLParagraphElement),
  moreHistory: control("tasks-more-history", HTMLButtonElement),
};

const transitions: Record<Status, readonly Status[]> = {
  open: ["open", "in_progress"],
  in_progress: ["in_progress", "closed"],
  closed: ["closed", "open"],
};

function element<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  text?: string,
): HTMLElementTagNameMap[K] {
  const result = document.createElement(tag);
  if (text !== undefined) result.textContent = text;
  return result;
}

function clean(value: string, maximum: number, label: string): string {
  const text = value.trim().normalize("NFC");
  if ([...text].length > maximum) throw new PlanError(`${label}最多 ${maximum} 字。`, 422);
  return text;
}

function snapshot(title: string, state: State): HTMLDivElement {
  const output = element("div");
  output.append(
    element("h4", title),
    element("p", `负责人 ${state.ownerName}`),
    element("p", `截止日期 ${state.deadline}`),
    element("p", statusLabels[state.status]),
  );
  if (state.result) output.append(element("p", `处理结果：${state.result}`));
  return output;
}

function historyItem(change: Change, timezone: string): HTMLLIElement {
  const item = element("li");
  const stamp = element(
    "time",
    new Intl.DateTimeFormat("zh-CN", {
      dateStyle: "medium",
      timeStyle: "short",
      timeZone: timezone,
    }).format(new Date(change.occurredAt)),
  );
  stamp.dateTime = change.occurredAt;
  item.append(element("h4", `${change.actorName} · 版本 ${change.revision}`), stamp);
  const values = element("div");
  values.className = "tasks-snapshots";
  if (change.before) values.append(snapshot("变更前", change.before));
  values.append(snapshot(change.before ? "变更后" : "创建时", change.after));
  item.append(values);
  if (change.changeReason) item.append(element("p", `变更原因：${change.changeReason}`));
  return item;
}

export function closeEditor(): void {
  if (ui.dialog.open) ui.dialog.close();
}

export function openEditor(
  scope: Scope,
  context: Context,
  id: string | null,
  saved: (task: Collaboration) => void,
  lost: (error: unknown) => void,
  intent: TaskIntent | null = null,
): void {
  const transfer = intent === "transfer";
  if (ui.dialog.open || (transfer && (id !== null || !context.canWrite || !context.child))) return;
  const lifetime = new AbortController();
  const { signal } = lifetime;
  const opener = document.activeElement;
  let current: Collaboration | null = null;
  let busy = false;
  let childCursor: string | null = null;
  let ownerCursor: string | null = null;
  let historyCursor: string | null = null;
  let ownersRequest: AbortController | null = null;
  let pending: { payload: string; key: string } | null = null;
  let conflict = false;
  let dirty = false;
  const newTask = id === null;
  ui.form.reset();
  ui.form.hidden = true;
  ui.detail.hidden = true;
  ui.detail.replaceChildren();
  ui.history.replaceChildren();
  ui.historySection.hidden = newTask;
  ui.historyNotice.textContent = "";
  ui.moreHistory.hidden = true;
  ui.sync.hidden = true;
  ui.close.disabled = false;
  ui.heading.textContent = transfer ? "转交协同事项" : newTask ? "新增协同事项" : "事项详情";
  ui.context.textContent = context.name;
  ui.notice.textContent = newTask ? "" : "正在读取事项…";
  ui.titleField.hidden = !newTask;
  ui.title.required = newTask;
  ui.childField.hidden = !newTask;
  ui.child.disabled = !newTask || Boolean(context.child);
  ui.noteField.hidden = !newTask;
  ui.noteLabel.textContent = transfer ? "转交原因" : "事项说明";
  ui.note.required = transfer;
  ui.save.textContent = transfer ? "保存转交事项" : "保存事项";
  ui.updateFields.hidden = newTask;
  ui.owner.replaceChildren(new Option("请先选择关联儿童", ""));
  ui.ownerNotice.textContent = "";
  ui.owner.disabled = true;
  ui.deadline.min = newTask ? context.today : "";
  ui.moreChildren.hidden = true;
  ui.moreOwners.hidden = true;
  ui.dialog.addEventListener(
    "close",
    () => {
      lifetime.abort();
      ownersRequest?.abort();
      ui.form.reset();
      ui.detail.replaceChildren();
      ui.history.replaceChildren();
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus();
    },
    { once: true },
  );
  ui.dialog.addEventListener(
    "cancel",
    (event) => {
      if (busy) event.preventDefault();
    },
    { signal },
  );
  window.addEventListener(
    "beforeunload",
    (event) => {
      if (ui.dialog.open && dirty && !busy) event.preventDefault();
    },
    { signal },
  );
  ui.close.addEventListener("click", closeEditor, { signal });
  ui.dialog.showModal();
  ui.heading.focus();

  function failure(error: unknown): void {
    if (signal.aborted) return;
    ui.notice.textContent = statusText(error);
    if (error instanceof PlanError && [401, 403, 404].includes(error.status)) {
      closeEditor();
      lost(error);
    }
  }

  function selectedOwner(): string | null {
    const value = ui.owner.value;
    return !ui.owner.disabled && ui.owner.selectedOptions[0]?.disabled === false && isUuid(value)
      ? value
      : null;
  }

  function saveState() {
    const requiresReopen = current?.status === "closed" && ui.status.value !== "open";
    ui.save.disabled =
      !context.canWrite || busy || conflict || !selectedOwner() || Boolean(requiresReopen);
    ui.close.disabled = busy;
    ui.resultField.hidden = current?.status === "closed";
  }

  async function loadChildren(append: boolean): Promise<void> {
    const boundary = append ? childCursor : null;
    ui.moreChildren.disabled = true;
    try {
      const page = await readChildren(scope, "", boundary, signal);
      signal.throwIfAborted();
      if (!append) ui.child.replaceChildren(new Option("请选择关联儿童", ""));
      for (const item of page.data) {
        if (![...ui.child.options].some((option) => option.value === item.childId))
          ui.child.add(new Option(item.nickname, item.childId));
      }
      childCursor = page.cursor;
      ui.moreChildren.hidden = childCursor === null;
      if (!append && !page.data.length) ui.notice.textContent = "当前机构范围内没有可选儿童。";
    } finally {
      ui.moreChildren.disabled = false;
    }
  }

  async function loadOwners(append: boolean, preferred?: string): Promise<void> {
    const child = current?.childId ?? context.child?.childId ?? ui.child.value;
    const retained = preferred ?? (append ? ui.owner.value : "");
    ownersRequest?.abort();
    const request = new AbortController();
    ownersRequest = request;
    const requestSignal = AbortSignal.any([signal, request.signal]);
    ui.owner.disabled = true;
    ui.moreOwners.disabled = true;
    if (!append) {
      ui.owner.replaceChildren(new Option("请选择负责人", ""));
      ui.moreOwners.hidden = true;
      ownerCursor = null;
    }
    if (!isUuid(child)) {
      ui.ownerNotice.textContent = "请先选择关联儿童。";
      saveState();
      return;
    }
    ui.ownerNotice.textContent = "正在核对可分配成员…";
    saveState();
    try {
      const page = await readAssignees(scope, child, append ? ownerCursor : null, requestSignal);
      requestSignal.throwIfAborted();
      for (const person of page.data) {
        if (![...ui.owner.options].some((option) => option.value === person.userId)) {
          ui.owner.add(
            new Option(`${person.displayName} · ${roleNames[person.role]}`, person.userId),
          );
        }
      }
      if (
        !append &&
        current?.ownerStatus === "eligible" &&
        ![...ui.owner.options].some((option) => option.value === current?.ownerId)
      )
        ui.owner.add(new Option(current.ownerName, current.ownerId));
      if ([...ui.owner.options].some((option) => option.value === retained))
        ui.owner.value = retained;
      ownerCursor = page.cursor;
      ui.moreOwners.hidden = ownerCursor === null;
      ui.ownerNotice.textContent =
        ui.owner.options.length < 2
          ? "当前没有可分配且有这名儿童访问权的成员。"
          : current?.ownerStatus === "unavailable"
            ? "原负责人已失权，请重新分配。"
            : "";
    } catch (error) {
      if (!requestSignal.aborted) failure(error);
    } finally {
      if (!requestSignal.aborted) {
        ui.owner.disabled = ui.owner.options.length < 2;
        ui.moreOwners.disabled = false;
        saveState();
      }
    }
  }

  function display(task: Collaboration): void {
    ui.heading.textContent = task.title;
    ui.context.textContent = `${context.name} · ${task.childName}`;
    ui.detail.hidden = false;
    ui.detail.replaceChildren(
      element(
        "p",
        `负责人 ${task.ownerName} · ${statusLabels[task.status]} · 版本 ${task.revision}`,
      ),
      element("p", `截止日期 ${task.deadline}${task.overdue ? " · 已超期" : ""}`),
    );
    if (task.note) ui.detail.append(element("p", `事项说明：${task.note}`));
    if (task.result) ui.detail.append(element("p", `处理结果：${task.result}`));
    if (task.ownerStatus !== "eligible")
      ui.detail.append(
        element(
          "p",
          task.ownerStatus === "unknown" ? "负责人权限暂无法核实。" : "原负责人已失权。",
        ),
      );
    if (!context.canWrite) return;
    ui.form.hidden = false;
    ui.deadline.value = task.deadline;
    ui.status.replaceChildren(
      ...transitions[task.status].map((status) => new Option(statusLabels[status], status)),
    );
    ui.status.value = task.status;
    ui.result.value = task.status === "closed" ? "" : (task.result ?? "");
    ui.reason.value = "";
    saveState();
  }

  async function loadHistory(append: boolean): Promise<void> {
    if (!id) return;
    ui.moreHistory.disabled = true;
    ui.historyNotice.textContent = "正在读取变更历史…";
    try {
      const page = await readHistory(scope, id, append ? historyCursor : null, signal);
      signal.throwIfAborted();
      if (!append) ui.history.replaceChildren();
      for (const entry of page.data) ui.history.append(historyItem(entry, context.timezone));
      historyCursor = page.cursor;
      ui.moreHistory.hidden = historyCursor === null;
      ui.historyNotice.textContent = ui.history.childElementCount
        ? ""
        : "当前没有可查看的变更记录。";
    } catch (error) {
      if (!signal.aborted) {
        ui.historyNotice.textContent = statusText(error);
        if (error instanceof PlanError && [401, 403, 404].includes(error.status)) failure(error);
      }
    } finally {
      ui.moreHistory.disabled = false;
    }
  }

  function content(): Create | Update {
    const ownerId = selectedOwner();
    const deadline = ui.deadline.value;
    if (!ownerId) throw new PlanError("请选择现有可分配成员。", 422);
    if (!isDay(deadline)) throw new PlanError("请填写截止日期。", 422);
    if (current === null) {
      const title = clean(ui.title.value, 80, "事项标题");
      const childId = context.child?.childId ?? ui.child.value;
      if (!title || !isUuid(childId)) throw new PlanError("请填写事项标题并选择关联儿童。", 422);
      if (deadline < context.today) throw new PlanError("截止日期不能早于机构当地今天。", 422);
      const note = clean(ui.note.value, 2_000, transfer ? "转交原因" : "事项说明");
      if (transfer && !note) throw new PlanError("请填写转交原因。", 422);
      return {
        orgId: scope.orgId,
        childId,
        title,
        ownerId,
        deadline,
        note: note || null,
      };
    }
    const status = ui.status.value;
    if (!isStatus(status)) throw new PlanError("请选择事项状态。", 422);
    const result = clean(ui.result.value, 2_000, "处理结果") || null;
    const changeReason = clean(ui.reason.value, 2_000, "变更原因");
    if (status === "closed" && !result) throw new PlanError("关闭前请填写处理结果。", 422);
    if (
      (current.status === "closed" ||
        (deadline !== current.deadline && deadline < context.today)) &&
      !changeReason
    )
      throw new PlanError("请填写变更原因。", 422);
    const patch: Update = {
      expectedRevision: current.revision,
      ...(ownerId !== current.ownerId ? { ownerId } : {}),
      ...(deadline !== current.deadline ? { deadline } : {}),
      ...(status !== current.status ? { status } : {}),
      ...(current.status !== "closed" && (status === "closed" || result !== current.result)
        ? { result }
        : {}),
      ...(changeReason ? { changeReason } : {}),
    };
    if (!["ownerId", "deadline", "status", "result"].some((key) => Object.hasOwn(patch, key)))
      throw new PlanError("请选择要保存的变更。", 422);
    return patch;
  }

  ui.form.addEventListener(
    "submit",
    (event) => {
      event.preventDefault();
      if (busy || conflict || !context.canWrite) return;
      void (async () => {
        try {
          const body = content();
          const payload = JSON.stringify(body);
          if (pending && payload !== pending.payload)
            throw new PlanError("请先用原内容重试并核对上次提交。", 0);
          pending ??= { payload, key: crypto.randomUUID() };
          busy = true;
          saveState();
          ui.notice.textContent = "正在保存…";
          let task: Collaboration;
          if ("childId" in body) {
            task = await createTask(scope, body, pending.key, signal);
          } else {
            if (!current) throw new PlanError("请重新打开要修改的事项。");
            task = await updateTask(scope, current.collaborationId, body, pending.key, signal);
          }
          signal.throwIfAborted();
          dirty = false;
          closeEditor();
          saved(task);
        } catch (error) {
          if (signal.aborted) return;
          if (error instanceof PlanError && error.status >= 400 && error.status < 500)
            pending = null;
          if (error instanceof PlanError && error.code === "REVISION_CONFLICT") {
            conflict = true;
            ui.sync.hidden = false;
          }
          if (error instanceof PlanError && error.code === "COLLABORATION_OWNER_UNAVAILABLE")
            void loadOwners(false);
          failure(error);
          if (pending) ui.notice.textContent += " 请保留原内容重试，以核对这次提交。";
        } finally {
          busy = false;
          saveState();
        }
      })();
    },
    { signal },
  );
  ui.form.addEventListener(
    "input",
    () => {
      dirty = true;
    },
    { signal },
  );
  ui.form.addEventListener(
    "change",
    () => {
      dirty = true;
    },
    { signal },
  );

  ui.sync.addEventListener(
    "click",
    () => {
      const old = current;
      if (!old || busy) return;
      const draft = {
        owner: ui.owner.value !== old.ownerId ? ui.owner.value : undefined,
        deadline: ui.deadline.value !== old.deadline ? ui.deadline.value : undefined,
        status: ui.status.value !== old.status ? ui.status.value : undefined,
        result:
          ui.result.value !== (old.status === "closed" ? "" : (old.result ?? ""))
            ? ui.result.value
            : undefined,
        reason: ui.reason.value,
      };
      ui.sync.disabled = true;
      void readTask(scope, old.collaborationId, signal)
        .then(async (task) => {
          signal.throwIfAborted();
          current = task;
          display(task);
          if (draft.deadline) ui.deadline.value = draft.deadline;
          if (
            draft.status &&
            [...ui.status.options].some((option) => option.value === draft.status)
          )
            ui.status.value = draft.status;
          if (draft.result !== undefined) ui.result.value = draft.result;
          ui.reason.value = draft.reason;
          await Promise.all([loadOwners(false, draft.owner ?? task.ownerId), loadHistory(false)]);
          if (signal.aborted) return;
          conflict = false;
          ui.sync.hidden = true;
          ui.notice.textContent = "已读取最新版本，请核对保留的修改后再保存。";
          saveState();
        })
        .catch(failure)
        .finally(() => {
          ui.sync.disabled = false;
        });
    },
    { signal },
  );
  for (const element of [ui.status, ui.owner])
    element.addEventListener("change", saveState, { signal });
  ui.child.addEventListener(
    "change",
    () => {
      void loadOwners(false);
    },
    { signal },
  );
  ui.moreOwners.addEventListener(
    "click",
    () => {
      void loadOwners(true);
    },
    { signal },
  );
  ui.moreChildren.addEventListener(
    "click",
    () => {
      void loadChildren(true).catch(failure);
    },
    { signal },
  );
  ui.moreHistory.addEventListener(
    "click",
    () => {
      void loadHistory(true);
    },
    { signal },
  );

  if (newTask && context.canWrite) {
    ui.form.hidden = false;
    if (context.child) {
      ui.child.replaceChildren(new Option(context.child.nickname, context.child.childId));
      ui.context.textContent = `${context.name} · ${context.child.nickname}`;
      void loadOwners(false);
    } else {
      ui.child.replaceChildren(new Option("请选择关联儿童", ""));
      void loadChildren(false).catch(failure);
    }
    saveState();
  } else if (id) {
    void readTask(scope, id, signal)
      .then((task) => {
        signal.throwIfAborted();
        current = task;
        ui.notice.textContent = "";
        display(task);
        if (context.canWrite) void loadOwners(false, task.ownerId);
        void loadHistory(false);
      })
      .catch(failure);
  }
}
