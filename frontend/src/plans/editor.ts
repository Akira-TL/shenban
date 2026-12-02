import { PlanError } from "./api.ts";
import { isDay, plannedMinutes, weekdays } from "./contracts.ts";
import type { Plan, PlanContext, PlanInput, TaskInput } from "./contracts.ts";
import { control } from "./navigation.ts";
import { TaskDialog } from "./task-dialog.ts";

function icon(name: string): HTMLElement {
  const element = document.createElement("i");
  element.className = `ph-duotone ph-${name}`;
  element.setAttribute("aria-hidden", "true");
  return element;
}

function taskAction(label: string, symbol: string, action: () => void): HTMLButtonElement {
  const element = document.createElement("button");
  element.type = "button";
  element.className = "plan-button";
  element.setAttribute("aria-label", label);
  element.append(icon(symbol));
  element.addEventListener("click", action);
  return element;
}

export class PlanEditor {
  readonly form = control("plan-form", HTMLFormElement);
  private readonly goal = control("plan-goal", HTMLTextAreaElement);
  private readonly start = control("plan-start", HTMLInputElement);
  private readonly end = control("plan-end", HTMLInputElement);
  private readonly list = control("plan-tasks", HTMLElement);
  private readonly empty = control("plan-task-empty", HTMLElement);
  private readonly count = control("plan-count", HTMLElement);
  private readonly minutes = control("plan-minutes", HTMLElement);
  private readonly zone = control("plan-zone", HTMLElement);
  private readonly add = control("plan-add", HTMLButtonElement);
  private readonly state = control("plan-state", HTMLElement);
  private readonly save = control("plan-save", HTMLButtonElement);
  private readonly discard = control("plan-discard", HTMLButtonElement);
  private readonly preview = control("plan-preview", HTMLButtonElement);
  private readonly previewDialog = control("plan-preview-dialog", HTMLDialogElement);
  private readonly removeDialog = control("plan-remove-dialog", HTMLDialogElement);
  private readonly taskDialog = new TaskDialog((item) => this.acceptTask(item));
  private context: PlanContext | null = null;
  private tasks: TaskInput[] = [];
  private baseline: Plan | null = null;
  private age: number | null = null;
  private editingIndex: number | null = null;
  private removingIndex: number | null = null;
  private editable = false;
  private busy = false;
  private changed = false;

  constructor(
    onSave: () => void,
    onPreviewError: (error: Error) => void,
    private readonly onChange: () => void,
  ) {
    this.form.addEventListener("submit", (event) => {
      event.preventDefault();
      onSave();
    });
    this.form.addEventListener("input", () => this.dirtied());
    this.add.addEventListener("click", () => this.openTask(null));
    this.preview.addEventListener("click", () => {
      try {
        this.showPreview();
      } catch (error) {
        if (error instanceof Error) onPreviewError(error);
      }
    });
    this.discard.addEventListener("click", () => this.restore());
    this.removeDialog.addEventListener("close", () => {
      const index = this.removingIndex;
      this.removingIndex = null;
      if (index === null || this.removeDialog.returnValue !== "remove" || !this.writable) return;
      this.tasks.splice(index, 1);
      this.dirtied();
      this.renderTasks();
      this.add.focus();
    });
  }

  get dirty(): boolean {
    return this.changed;
  }
  get writable(): boolean {
    return this.editable && !this.busy;
  }

  show(
    context: PlanContext,
    age: number | null,
    baseline: Plan | null,
    editable: boolean,
    copy = false,
  ): void {
    this.context = context;
    this.age = age;
    this.baseline = baseline;
    this.editable = editable;
    this.busy = false;
    const timezone = context.timezone === "Asia/Shanghai" ? "北京时间" : context.timezone;
    this.zone.textContent = `家庭时区 ${timezone}`;
    this.restore();
    if (copy) this.dirtied();
  }

  clear(): void {
    this.closeDialogs();
    this.context = null;
    this.baseline = null;
    this.age = null;
    this.editable = false;
    this.busy = false;
    this.changed = false;
    this.goal.value = this.start.value = this.end.value = "";
    this.zone.textContent = "";
    this.tasks = [];
    this.updateControls();
    this.renderTasks();
  }

  setBusy(value: boolean): void {
    this.busy = value;
    if (value) this.closeDialogs();
    this.updateControls();
    this.renderTasks();
  }

  body(): PlanInput {
    const context = this.context;
    const goal = this.goal.value.trim().normalize("NFC");
    if (!context) throw new PlanError("请选择有权管理的儿童。");
    if (!goal || [...goal].length > 2000 || goal.includes("\u0000")) {
      this.goal.focus();
      throw new PlanError("训练目标须为 1 至 2000 个字符。");
    }
    const startDate = this.start.value;
    const endDate = this.end.value;
    if (!isDay(startDate) || !isDay(endDate) || endDate < startDate) {
      this.end.focus();
      throw new PlanError("请核对开始和结束日期，结束日期不能早于开始日期。");
    }
    return { goal, startDate, endDate, timezone: context.timezone, tasks: [...this.tasks] };
  }

  private closeDialogs(): void {
    this.taskDialog.close();
    this.editingIndex = this.removingIndex = null;
    if (this.removeDialog.open) this.removeDialog.close();
    if (this.previewDialog.open) this.previewDialog.close();
    control("plan-preview-summary", HTMLElement).textContent = "";
    control("plan-preview-days", HTMLElement).replaceChildren();
    control("plan-remove-name", HTMLElement).textContent = "";
  }

  private restore(): void {
    this.closeDialogs();
    const plan = this.baseline;
    this.goal.value = plan?.goal ?? "";
    this.start.value = plan?.startDate ?? this.context?.today ?? "";
    this.end.value = plan?.endDate ?? "";
    this.tasks = [...(plan?.tasks ?? [])];
    this.changed = false;
    this.updateControls();
    this.renderTasks();
    this.onChange();
  }

  private dirtied(): void {
    if (this.writable) this.changed = true;
    this.updateControls();
    this.onChange();
  }

  private updateControls(): void {
    const editable = this.writable;
    this.goal.readOnly = !editable;
    this.start.readOnly = this.end.readOnly = !editable;
    this.add.hidden = this.save.hidden = this.discard.hidden = !this.editable;
    this.save.disabled = !editable || (this.baseline !== null && !this.changed);
    this.discard.disabled = !editable || !this.changed;
    this.add.disabled = !editable;
    this.preview.disabled = this.busy;
    if (!this.editable) this.state.textContent = "只读";
    else if (this.changed) this.state.textContent = "待保存";
    else this.state.textContent = this.baseline ? `草稿 r${this.baseline.revision}` : "未保存";
    this.form.setAttribute("aria-busy", String(this.busy));
  }

  private openTask(index: number | null): void {
    if (!this.writable) return;
    this.editingIndex = index;
    this.taskDialog.open(index === null ? null : (this.tasks[index] ?? null), this.age);
  }

  private acceptTask(item: TaskInput): void {
    if (!this.writable) return;
    if (this.editingIndex === null) this.tasks.push(item);
    else this.tasks[this.editingIndex] = item;
    this.editingIndex = null;
    this.dirtied();
    this.renderTasks();
  }

  private remove(index: number, task: TaskInput): void {
    if (!this.writable) return;
    this.removingIndex = index;
    control("plan-remove-name", HTMLElement).textContent = task.name;
    this.removeDialog.returnValue = "";
    this.removeDialog.showModal();
  }

  private renderTasks(): void {
    this.list.replaceChildren(
      ...this.tasks.map((task, index) => {
        const row = document.createElement("li");
        row.className = "plan-task";
        const symbol = document.createElement("span");
        symbol.className = "plan-task-icon";
        symbol.append(icon("book-open-text"));
        const text = document.createElement("div");
        const title = document.createElement("h3");
        title.textContent = task.name;
        const schedule = document.createElement("p");
        const days = weekdays.filter((_, day) => task.weekdayMask & (1 << day)).join("、");
        schedule.textContent = `${days} · 每天 ${task.minutesPerDay} 分钟`;
        text.append(title, schedule);
        row.append(symbol, text);
        if (this.editable) {
          const controls = document.createElement("div");
          controls.className = "plan-task-controls";
          const edit = taskAction(`修改${task.name}`, "pencil-simple", () => this.openTask(index));
          const remove = taskAction(`移除${task.name}`, "trash", () => this.remove(index, task));
          edit.disabled = remove.disabled = !this.writable;
          controls.append(edit, remove);
          row.append(controls);
        }
        return row;
      }),
    );
    this.empty.hidden = this.tasks.length > 0;
    this.empty.textContent = this.editable
      ? "暂无训练任务。可从已审核资源中添加。"
      : "此版本暂无训练任务。";
    this.count.textContent = `${this.tasks.length} 项`;
    this.minutes.textContent = String(plannedMinutes(this.tasks));
  }

  private showPreview(): void {
    const draft = this.body();
    control("plan-preview-summary", HTMLElement).textContent =
      `${this.context?.nickname ?? ""} · ${draft.startDate} 至 ${draft.endDate} · 每周 ${plannedMinutes(draft.tasks)} 分钟`;
    control("plan-preview-days", HTMLElement).replaceChildren(
      ...weekdays.map((day, index) => {
        const cell = document.createElement("li");
        const minutes = draft.tasks
          .filter((task) => task.weekdayMask & (1 << index))
          .reduce((sum, task) => sum + task.minutesPerDay, 0);
        const value = document.createElement("strong");
        value.textContent = `${minutes} 分钟`;
        cell.append(day, value);
        return cell;
      }),
    );
    this.previewDialog.showModal();
  }
}
