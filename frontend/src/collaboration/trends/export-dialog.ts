import { element } from "../../grants/view/dom.ts";
import { periodText, scoreText } from "../../parent-trends/format.ts";
import { control } from "../../plans/navigation.ts";
import { responseStatus } from "../children/api.ts";
import {
  capabilityCountsText,
  capabilityLabels,
  capabilitySourceText,
} from "../overview/capabilities.ts";
import type { OrganizationMetrics } from "../overview/contracts.ts";
import { taskCount } from "./comparison.ts";
import {
  createExport,
  downloadExport,
  taskDenominator,
  type ExportOperation,
  type ExportReceipt,
  type ExportScope,
} from "./export-api.ts";

export interface ExportPreview extends ExportScope {
  readonly organizationName: string;
  readonly groupName: string;
  readonly csrf: (signal: AbortSignal) => Promise<string>;
}

const granularityNames = { day: "按日", week: "按周", month: "按月" } as const;

function capabilityPreview(title: string, data: OrganizationMetrics): HTMLElement[] {
  const label = element("dt", "", title);
  const value = element("dd");
  const series = data.capabilitySeries ?? [];
  if (series.length === 0) {
    value.textContent = "暂无可用的签发报告能力数据";
  } else {
    const list = element("ul", "org-trends-export-capabilities");
    for (const entry of series) {
      const item = element("li");
      item.append(
        element(
          "strong",
          "",
          `${capabilityLabels[entry.metric]} ${scoreText(entry.summary.value)}`,
        ),
        element("p", "plan-caption", capabilitySourceText(entry)),
        element("p", "plan-caption", capabilityCountsText(entry.summary)),
      );
      list.append(item);
    }
    value.append(list);
  }
  return [label, value];
}

export class ExportDialog {
  private readonly dialog = control("org-trends-export-dialog", HTMLDialogElement);
  private readonly form = control("org-trends-export-form", HTMLFormElement);
  private readonly scope = control("org-trends-export-scope", HTMLElement);
  private readonly purpose = control("org-trends-purpose", HTMLTextAreaElement);
  private readonly error = control("org-trends-export-error", HTMLElement);
  private readonly status = control("org-trends-export-status", HTMLElement);
  private readonly cancel = control("org-trends-export-close", HTMLButtonElement);
  private readonly submit = control("org-trends-export-submit", HTMLButtonElement);
  private readonly download = control("org-trends-export-download", HTMLButtonElement);
  private readonly refresh = control("org-trends-export-refresh", HTMLButtonElement);
  private target: ExportPreview | null = null;
  private operation: ExportOperation | null = null;
  private receipt: ExportReceipt | null = null;
  private controller: AbortController | null = null;
  private expiry: ReturnType<typeof setTimeout> | undefined;
  private needsRefresh = false;

  constructor(
    trigger: HTMLButtonElement,
    private readonly sessionLost: () => void,
    reload: () => void,
  ) {
    trigger.addEventListener("click", () => this.open());
    this.cancel.addEventListener("click", () => this.dialog.close());
    this.dialog.addEventListener("cancel", (event) => {
      if (this.controller !== null) event.preventDefault();
    });
    this.dialog.addEventListener("close", () => {
      if (!this.dialog.open && !trigger.disabled && trigger.getClientRects().length > 0)
        trigger.focus();
    });
    this.form.addEventListener("submit", (event) => {
      event.preventDefault();
      void this.create();
    });
    this.purpose.addEventListener("input", () => this.fieldError(""));
    this.download.addEventListener("click", () => void this.save());
    this.refresh.addEventListener("click", reload);
  }

  setTarget(target: ExportPreview | null): void {
    this.controller?.abort();
    this.controller = null;
    window.clearTimeout(this.expiry);
    this.target = target;
    this.operation = null;
    this.receipt = null;
    this.needsRefresh = false;
    this.scope.replaceChildren();
    this.form.reset();
    this.status.textContent = "";
    this.fieldError("");
    if (this.dialog.open) this.dialog.close();
    this.render();
  }

  private open(): void {
    if (!this.target || this.dialog.open) return;
    const { organizationName, groupName, current, previous } = this.target;
    const fields = [
      ["机构", organizationName],
      ["班组", groupName],
      ["本期", `${periodText(current.period)} · ${current.period.timezone}`],
      ["统计粒度", granularityNames[current.granularity]],
      ["本期任务分母", taskCount(taskDenominator(current))],
    ];
    if (previous) {
      fields.push(
        ["对照周期", periodText(previous.period)],
        ["对照任务分母", taskCount(taskDenominator(previous))],
      );
    }
    this.scope.replaceChildren(
      ...fields.flatMap(([name, value]) => [element("dt", "", name), element("dd", "", value)]),
      ...capabilityPreview("本期能力", current),
      ...(previous ? capabilityPreview("对照期能力", previous) : []),
    );
    this.render();
    this.dialog.showModal();
    (this.needsRefresh
      ? this.refresh
      : this.receipt
        ? this.download
        : this.operation
          ? this.submit
          : this.purpose
    ).focus();
  }

  private fieldError(message: string): void {
    this.error.textContent = message;
    if (message) {
      this.purpose.setAttribute("aria-invalid", "true");
      this.purpose.setAttribute("aria-describedby", this.error.id);
    } else {
      this.purpose.removeAttribute("aria-invalid");
      this.purpose.removeAttribute("aria-describedby");
    }
  }

  private render(): void {
    const busy = this.controller !== null;
    this.purpose.readOnly =
      busy || this.needsRefresh || this.operation !== null || this.receipt !== null;
    this.submit.disabled = busy || this.needsRefresh;
    this.submit.hidden = this.receipt !== null || this.needsRefresh;
    this.submit.textContent = !busy && this.operation ? "重试原申请" : "确认导出";
    this.download.disabled = busy;
    this.download.hidden = this.receipt === null;
    this.refresh.hidden = !this.needsRefresh;
    this.cancel.disabled = busy;
    this.cancel.textContent = this.receipt ? "关闭" : "取消";
  }

  private expired(): void {
    window.clearTimeout(this.expiry);
    this.receipt = null;
    this.operation = null;
    this.status.textContent = "汇总文件已过期，请重新申请。";
    this.render();
    if (this.dialog.open && !this.submit.disabled) this.submit.focus();
  }

  private expireAt(receipt: ExportReceipt): void {
    const remaining = receipt.deadline - performance.now();
    if (remaining <= 0) this.expired();
    else
      this.expiry = setTimeout(
        () => {
          if (this.receipt === receipt) this.expireAt(receipt);
        },
        Math.min(remaining, 2_147_483_647),
      );
  }

  private async create(): Promise<void> {
    const target = this.target;
    if (!target || this.controller || this.receipt || this.needsRefresh) return;
    const purpose = this.purpose.value.trim().normalize("NFC");
    if (!purpose || [...purpose].length > 200) {
      this.fieldError(purpose ? "导出用途不得超过 200 字。" : "请输入导出用途。");
      this.purpose.focus();
      return;
    }
    this.fieldError("");
    const operation = this.operation ?? { purpose, key: crypto.randomUUID() };
    this.operation = operation;
    this.purpose.value = operation.purpose;
    await this.run(
      "正在核验权限并生成汇总文件…",
      async (signal) => {
        const csrf = await target.csrf(signal);
        const receipt = await createExport(target, operation, csrf, signal);
        signal.throwIfAborted();
        if (receipt.status === "expired" || receipt.deadline <= performance.now()) {
          this.expired();
          return;
        }
        this.receipt = receipt;
        this.status.textContent = "汇总文件已生成，可以下载。";
        this.expireAt(receipt);
      },
      true,
    );
    if (this.dialog.open && !this.download.hidden && !this.download.disabled) this.download.focus();
  }

  private async save(): Promise<void> {
    const target = this.target;
    const receipt = this.receipt;
    if (!target || !receipt || this.controller) return;
    if (receipt.deadline <= performance.now()) {
      this.expired();
      return;
    }
    await this.run("正在复核权限并读取汇总文件…", async (signal) => {
      await target.csrf(signal);
      const file = await downloadExport(receipt, target, signal);
      signal.throwIfAborted();
      if (receipt !== this.receipt || receipt.deadline <= performance.now()) {
        this.expired();
        return;
      }
      const url = URL.createObjectURL(file);
      const link = element("a");
      link.href = url;
      link.download = `声伴群组汇总-${target.current.period.start}-${target.current.period.end}.json`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1_500);
      this.status.textContent = "文件已交给浏览器下载。";
    });
  }

  private async run(
    message: string,
    action: (signal: AbortSignal) => Promise<void>,
    creating = false,
  ): Promise<void> {
    const controller = new AbortController();
    this.controller = controller;
    this.status.textContent = message;
    this.render();
    try {
      await action(controller.signal);
    } catch (error) {
      if (controller.signal.aborted) return;
      const status = responseStatus(error);
      if (status === 401) this.sessionLost();
      else if (status === 410) this.expired();
      else if (status === 403 || status === 404 || status === 409) {
        window.clearTimeout(this.expiry);
        this.receipt = null;
        this.operation = null;
        this.needsRefresh = true;
        this.status.textContent =
          status === 409
            ? creating
              ? "原导出申请状态无法核对，请重新读取。"
              : "统计数据已有变化，请重新读取后核对导出范围、任务分母和能力统计。"
            : "当前授权范围无法导出或下载。";
      } else if (creating && (status === 0 || status === 408 || status === 429 || status >= 500)) {
        this.status.textContent = "未能确认导出结果，可用原用途重试。";
      } else if (creating) {
        this.operation = null;
        this.status.textContent = "服务未接受导出申请，请核对用途、统计范围或服务配置。";
      } else {
        this.status.textContent = "暂时无法取得文件，请重试下载。";
      }
    } finally {
      if (this.controller === controller) {
        this.controller = null;
        this.render();
        if (this.needsRefresh && this.dialog.open) this.refresh.focus();
      }
    }
  }
}
