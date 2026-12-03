import type { ChildSummary, Plan } from "../../plans/contracts.ts";
import { control } from "../../plans/navigation.ts";
import type { Detail, Preview, Result, ResultState, Summary } from "./api.ts";

export function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  content?: string,
  className?: string,
) {
  const node = document.createElement(tag);
  if (content !== undefined) node.textContent = content;
  if (className) node.className = className;
  return node;
}

export const states: Readonly<Record<ResultState, string>> = {
  pending: "等待处理",
  published: "已发布",
  failed: "发布失败",
  withdrawing: "撤回中",
  withdrawn: "已撤回",
  withdrawal_failed: "撤回失败",
  withdrawal_unknown: "撤回结果暂无法核对",
};

const batchStatuses: Readonly<Record<Detail["status"], string>> = {
  processing: "处理中",
  completed: "处理完成",
  completed_with_errors: "处理完成，存在失败",
  unknown: "部分结果暂无法核对",
};

const errors: Readonly<Record<string, string>> = {
  GRANT_DENIED: "授权已失效或缺少分发权限",
  SESSION_EXPIRED: "执行时账号会话已失效",
  REVISION_CONFLICT: "计划版本或排程已变化",
  PLAN_PREVIEW_CHANGED: "发布条件已变化",
  SERVICE_UNAVAILABLE: "发布条件或服务暂不可用",
  VALIDATION_FAILED: "训练资源、适用年龄或生效区间未通过校验",
  RESOURCE_NOT_FOUND: "相关资料已失效或不可访问",
  AUTHORITY_CHANGED: "原撤回授权已变化",
  WITHDRAWAL_FAILED: "撤回任务执行失败",
  STATE_TRANSITION_INVALID: "当前版本状态无法执行此操作",
};

export const planStatuses: Readonly<Record<Plan["status"], string>> = {
  draft: "草稿",
  published: "已发布",
  active: "生效中",
  superseded: "已被替代",
  withdrawing: "撤回中",
  withdrawn: "已撤回",
};

const time = new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" });

export function dateTime(value: string): string {
  return time.format(new Date(value));
}

export function planLabel(plan: Pick<Plan, "version" | "status">): string {
  return plan.version > 0
    ? `第 ${plan.version} 版 · ${planStatuses[plan.status]}`
    : planStatuses[plan.status];
}

export function errorLabel(error: string): string {
  return errors[error] ?? "本项操作失败，请重新核对。";
}

export function showTasks(
  plan: Pick<Plan, "tasks" | "goal" | "weeklyMinutes" | "startDate" | "endDate">,
) {
  const tasks = el("ul", undefined, "batch-lanes");
  for (const task of plan.tasks) {
    const item = el("li", undefined, "batch-task");
    item.append(
      el("strong", task.name),
      el(
        "span",
        `每周 ${task.days} 天 · 每天 ${task.minutesPerDay} 分钟 · 每周预计 ${task.days * task.minutesPerDay} 分钟`,
      ),
    );
    tasks.append(item);
  }
  return [
    el("p", plan.goal),
    el(
      "p",
      `${plan.startDate} 至 ${plan.endDate} · 每周预计 ${plan.weeklyMinutes} 分钟`,
      "plan-caption",
    ),
    tasks.childElementCount ? tasks : el("p", "该计划尚未安排训练任务。", "plan-notice"),
  ];
}

export function renderPreview(preview: Preview): HTMLElement {
  const wrapper = el("div");
  wrapper.append(el("h3", `模板 ${planLabel(preview.template)}`), ...showTasks(preview.template));
  const rows = el("ul", undefined, "batch-lanes");
  for (const target of preview.targets) {
    const row = el("li", undefined, "batch-task");
    row.append(el("strong", target.nickname));
    const schedule = target.schedule;
    row.append(
      el(
        "span",
        schedule
          ? `预计第 ${schedule.version} 版 · ${schedule.coverageStart} 至 ${schedule.coverageEnd} · ${schedule.timezone}`
          : errorLabel(target.errorCode ?? "VALIDATION_FAILED"),
      ),
    );
    if (schedule)
      row.append(
        el("small", `生效时刻（本机时区） ${dateTime(schedule.effectiveAt)}`, "plan-caption"),
      );
    rows.append(row);
  }
  wrapper.append(el("h3", "已明确选择的儿童"), rows);
  return wrapper;
}

function resultRow(result: Result): HTMLLIElement {
  const row = el("li", undefined, "batch-result");
  const label = el("div");
  label.append(
    el("strong", result.nickname ?? "当前无权查看的对象"),
    el("p", states[result.status]),
  );
  if (result.errorCode) label.append(el("p", errorLabel(result.errorCode), "plan-caption"));
  if (result.publication) {
    const receipt = result.publication;
    label.append(
      el(
        "p",
        `第 ${receipt.version} 版 · 已安排 ${receipt.scheduledCount} 项 · ${dateTime(receipt.effectiveAt)} 生效`,
        "plan-caption",
      ),
      el("p", `版本 ${receipt.planVersionId}`, "batch-id"),
      el("p", `投递编号 ${receipt.deliveryId}`, "batch-id"),
    );
  }
  if (result.withdrawal) {
    label.append(el("p", `撤回原因 ${result.withdrawal.reason}`, "plan-caption"));
    if (result.withdrawal.status === "succeeded") {
      label.append(
        el("p", `已撤回 ${result.withdrawal.withdrawnCount} 项未来安排`, "plan-caption"),
      );
    }
    label.append(el("p", `撤回编号 ${result.withdrawal.withdrawalId}`, "batch-id"));
  }
  row.append(label);
  return row;
}

export class BatchView {
  readonly org = control("batches-org", HTMLSelectElement);
  readonly group = control("batches-group", HTMLSelectElement);
  readonly templateChild = control("batches-template-child", HTMLSelectElement);
  readonly templateVersion = control("batches-template-version", HTMLSelectElement);
  readonly template = control("batches-template", HTMLElement);
  readonly templateMessage = control("batches-template-message", HTMLElement);
  readonly editor = control("batches-editor", HTMLAnchorElement);
  readonly message = control("batches-message", HTMLElement);
  readonly moreChildren = control("batches-more-children", HTMLButtonElement);
  readonly moreHistory = control("batches-more-history", HTMLButtonElement);
  readonly directoryMessage = control("batches-directory-message", HTMLElement);
  readonly historyMessage = control("batches-history-message", HTMLElement);
  readonly context = control("batches-context", HTMLElement);
  readonly content = control("batches-content", HTMLElement);
  readonly scope = control("batches-scope", HTMLElement);
  readonly resultMessage = control("batches-result-message", HTMLElement);
  readonly detail = control("batches-detail", HTMLElement);
  readonly targetField = control("batches-target-field", HTMLFieldSetElement);
  readonly preview = control("batches-preview", HTMLButtonElement);
  readonly retry = control("batches-open-retry", HTMLButtonElement);
  readonly withdraw = control("batches-open-withdraw", HTMLButtonElement);
  readonly resend = control("batches-resend", HTMLButtonElement);
  readonly reload = control("batches-reload", HTMLButtonElement);
  readonly effective = control("batches-effective", HTMLInputElement);
  readonly dialog = control("batches-dialog", HTMLDialogElement);
  readonly dialogDate = control("batches-dialog-date", HTMLInputElement);
  readonly dialogReason = control("batches-reason", HTMLTextAreaElement);
  readonly dialogMessage = control("batches-dialog-message", HTMLElement);
  readonly dialogConfirm = control("batches-dialog-confirm", HTMLButtonElement);

  showTargets(
    children: readonly ChildSummary[],
    selected: Set<string>,
    write: boolean,
    change: () => void,
  ) {
    const labels = children.map((child) => {
      const id = child.childId.toLowerCase();
      const input = el("input");
      input.type = "checkbox";
      input.checked = selected.has(id);
      input.disabled = !write || !child.scopes?.includes("plan.write");
      const label = el("label");
      label.append(input, `${child.nickname}${input.disabled ? " · 无分发权限" : ""}`);
      input.addEventListener("change", () => {
        if (input.checked) {
          if (selected.size >= 100) input.checked = false;
          else selected.add(id);
        } else selected.delete(id);
        change();
      });
      return label;
    });
    control("batches-targets", HTMLElement).replaceChildren(...labels);
    control("batches-access-note", HTMLElement).hidden = write;
  }

  targetCount(count: number) {
    control("batches-target-count", HTMLElement).textContent = `已选 ${count} 人`;
  }

  showHistory(items: readonly Summary[], selected: string | null, open: (id: string) => void) {
    control("batches-history", HTMLElement).replaceChildren(
      ...items.map((item) => {
        const li = el("li");
        const button = el("button", dateTime(item.createdAt), "plan-button");
        button.type = "button";
        button.setAttribute("aria-pressed", String(item.batchId === selected));
        button.append(el("small", ` · ${item.batchId.slice(-8)}`, "batch-id"));
        button.addEventListener("click", () => open(item.batchId));
        li.append(button);
        return li;
      }),
    );
  }

  clearResult(messages: string) {
    control("batches-results", HTMLElement).replaceChildren();
    control("batches-operations", HTMLElement).replaceChildren();
    this.resultMessage.textContent = messages;
    this.retry.disabled = this.withdraw.disabled = true;
  }

  showBatch(
    batch: Detail,
    retry: Set<string>,
    withdraw: Set<string>,
    writable: boolean,
    change: () => void,
    resume: (operation: string) => void,
  ) {
    const summary = [
      `批次 ${batch.batchId}`,
      dateTime(batch.createdAt),
      batchStatuses[batch.status],
    ];
    this.resultMessage.textContent = summary.join(" · ");
    const busy = batch.operations.some(({ pending }) => pending);
    const visible = el("ul", undefined, "batch-lanes");
    for (const item of batch.results) {
      const row = resultRow(item);
      const child = item.childId;
      const failed = item.status === "failed";
      const removable =
        item.publication && (item.status === "published" || item.status === "withdrawal_failed");
      if (child && writable && (failed || removable)) {
        const set = failed ? retry : withdraw;
        const label = el("label");
        const check = el("input");
        check.type = "checkbox";
        check.checked = set.has(child);
        check.disabled = busy;
        check.addEventListener("change", () => {
          if (check.checked) set.add(child);
          else set.delete(child);
          change();
        });
        label.append(check, failed ? "选中重试" : "选中撤回");
        row.append(label);
      }
      visible.append(row);
    }
    const heading = batch.templateSnapshot
      ? el("p", `冻结模板 ${planLabel(batch.templateSnapshot)}`)
      : null;
    control("batches-results", HTMLElement).replaceChildren(
      ...(heading ? [heading, visible] : [visible]),
    );
    const names = { publish: "初次分发", retry: "重试分发", withdraw: "撤回申请" };
    const host = control("batches-operations", HTMLElement);
    const open = new Set(
      [...host.querySelectorAll("details[open]")].map((item) => (item as HTMLElement).dataset.id),
    );
    host.replaceChildren(
      ...batch.operations.map((operation) => {
        const log = el("details");
        log.dataset.id = operation.batchOperationId;
        log.open = open.has(operation.batchOperationId);
        log.append(el("summary", `${names[operation.kind]} · ${dateTime(operation.createdAt)}`));
        if (operation.pending && writable) {
          const button = el("button", "继续未处理对象", "plan-button");
          button.type = "button";
          button.addEventListener("click", () => resume(operation.batchOperationId));
          log.append(button);
        }
        const list = el("ul", undefined, "batch-lanes");
        list.append(...operation.results.map(resultRow));
        log.append(list);
        return log;
      }),
    );
  }
}
