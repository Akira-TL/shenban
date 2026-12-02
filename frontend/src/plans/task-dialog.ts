import { listResources, readResource } from "./api.ts";
import { occupiedDays, resourceNames, weekdays } from "./contracts.ts";
import type { ResourceChoice, TaskInput, TrainingResource } from "./contracts.ts";
import { control, statusText } from "./navigation.ts";

export class TaskDialog {
  private readonly dialog = control("plan-task-dialog", HTMLDialogElement);
  private readonly form = control("plan-task-form", HTMLFormElement);
  private readonly title = control("plan-task-title", HTMLElement);
  private readonly name = control("plan-task-name", HTMLInputElement);
  private readonly type = control("plan-resource-type", HTMLSelectElement);
  private readonly resource = control("plan-resource", HTMLSelectElement);
  private readonly duration = control("plan-task-minutes", HTMLInputElement);
  private readonly note = control("plan-resource-note", HTMLElement);
  private readonly error = control("plan-task-error", HTMLElement);
  private readonly checks: HTMLInputElement[];
  private request: AbortController | null = null;
  private original: TaskInput | null = null;
  private age: number | null = null;
  private choices: readonly ResourceChoice[] = [];

  constructor(private readonly accept: (task: TaskInput) => void) {
    const days = control("plan-weekdays", HTMLFieldSetElement);
    this.checks = weekdays.map((name, index) => {
      const label = document.createElement("label");
      const input = document.createElement("input");
      input.type = "checkbox";
      input.value = String(1 << index);
      label.append(input, name);
      days.append(label);
      return input;
    });
    this.type.addEventListener("change", () => void this.load());
    this.resource.addEventListener("change", () => {
      const selected = this.choices.find((item) => item.versionId === this.resource.value);
      if (selected && !this.name.value.trim()) this.name.value = selected.title;
    });
    control("plan-task-cancel", HTMLButtonElement).addEventListener("click", () => this.close());
    this.dialog.addEventListener("close", () => this.stop());
    this.form.addEventListener("submit", (event) => this.submit(event));
  }

  open(task: TaskInput | null, age: number | null): void {
    this.original = task;
    this.age = age;
    this.title.textContent = task ? "编辑训练任务" : "添加训练任务";
    this.name.value = task?.name ?? "";
    this.duration.value = String(task?.minutesPerDay ?? 5);
    this.error.textContent = "";
    this.type.value = "word";
    for (const check of this.checks)
      check.checked = ((task?.weekdayMask ?? 0) & Number(check.value)) !== 0;
    this.dialog.showModal();
    this.name.focus();
    void this.load(task?.contentVersionId);
  }

  close(): void {
    this.stop();
    if (this.dialog.open) this.dialog.close();
  }

  private stop(): void {
    this.request?.abort();
    this.request = null;
    this.original = null;
    this.choices = [];
    this.name.value = "";
    this.resource.replaceChildren();
  }

  private async load(preferred?: string): Promise<void> {
    this.request?.abort();
    const request = new AbortController();
    this.request = request;
    this.choices = [];
    this.resource.disabled = true;
    this.resource.replaceChildren(new Option("正在读取…", ""));
    this.note.textContent = "";
    try {
      const previous = preferred
        ? await readResource(preferred, request.signal).catch(() => null)
        : null;
      if (this.request !== request) return;
      if (previous !== null) this.type.value = previous.type;
      const kind = this.type.value;
      if (!Object.hasOwn(resourceNames, kind)) return;
      const choices = await listResources(kind as TrainingResource, request.signal);
      if (this.request !== request) return;
      const age = this.age;
      this.choices = choices.filter(
        (entry) =>
          age === null || (entry.ageRange.minYears <= age && age <= entry.ageRange.maxYears),
      );
      this.resource.replaceChildren(
        new Option("选择资源", ""),
        ...this.choices.map(
          (entry) => new Option(`${entry.title} · v${entry.version}`, entry.versionId),
        ),
      );
      this.resource.value = this.choices.some((item) => item.versionId === preferred)
        ? (preferred ?? "")
        : "";
      this.note.textContent = this.choices.length === 0 ? "这个分类暂无可用的已审核资源。" : "";
    } catch (error) {
      if (this.request !== request) return;
      this.resource.replaceChildren(new Option("暂无法读取", ""));
      this.note.textContent = statusText(error);
    } finally {
      if (this.request === request) this.resource.disabled = false;
    }
  }

  private submit(event: SubmitEvent): void {
    event.preventDefault();
    const name = this.name.value.trim().normalize("NFC");
    const minutesPerDay = this.duration.valueAsNumber;
    const weekdayMask = this.checks.reduce(
      (mask, check) => mask | (check.checked ? Number(check.value) : 0),
      0,
    );
    const chosen = this.choices.find((entry) => entry.versionId === this.resource.value);
    if (!name || [...name].length > 40 || name.includes("\u0000")) {
      this.error.textContent = "任务名称须为 1 至 40 个字符。";
      this.name.focus();
    } else if (!chosen || chosen.completionPolicy === null) {
      this.error.textContent = "请选择一个当前可用的资源版本。";
      this.resource.focus();
    } else if (!weekdayMask) {
      this.error.textContent = "请至少选择一天。";
      this.checks[0]?.focus();
    } else if (!Number.isInteger(minutesPerDay) || minutesPerDay < 1 || minutesPerDay > 60) {
      this.error.textContent = "每天时长须为 1 至 60 分钟的整数。";
      this.duration.focus();
    } else {
      this.accept({
        planTaskId: this.original?.planTaskId,
        name,
        minutesPerDay,
        weekdayMask,
        days: occupiedDays(weekdayMask),
        contentVersionId: chosen.versionId,
        completionPolicyId: chosen.completionPolicy.completionPolicyId,
      });
      this.close();
    }
  }
}
