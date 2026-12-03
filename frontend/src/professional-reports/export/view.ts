import type { ExportFormat, ExportOperation } from "./api.ts";

const formMarkup = `
  <form class="report-export-form" autocomplete="off" novalidate>
    <header>
      <h2 id="report-export-title" tabindex="-1">导出签发报告</h2>
      <p id="report-export-scope"></p>
      <p class="report-export-caption">文件仅包含所选签发快照。</p>
    </header>
    <fieldset id="report-export-fields" aria-label="导出信息" hidden>
      <label for="report-export-format">文件格式</label>
      <select id="report-export-format" name="format" required></select>
      <label for="report-export-purpose">导出用途</label>
      <input id="report-export-purpose" name="purpose" required />
      <label class="report-export-confirm">
        <input id="report-export-confirm" type="checkbox" required />
        已核对儿童、报告版本和导出用途
      </label>
      <p id="report-export-error" role="alert"></p>
    </fieldset>
    <p id="report-export-status" role="status" tabindex="-1"></p>
    <div class="report-export-actions">
      <button id="report-export-close" type="button">关闭</button>
      <button id="report-export-check" type="button" hidden></button>
      <button id="report-export-submit" type="submit" hidden>确认申请</button>
      <button id="report-export-download" type="button" hidden>下载文件</button>
    </div>
  </form>
`;

interface ExportDisplay {
  readonly editable: boolean;
  readonly pending: boolean;
  readonly form: boolean;
  readonly download: boolean;
  readonly check: string;
  readonly status: string;
  readonly busy: boolean;
}

export class ExportView {
  readonly form: HTMLFormElement;
  readonly format: HTMLSelectElement;
  readonly purpose: HTMLInputElement;
  readonly confirmation: HTMLInputElement;
  readonly check: HTMLButtonElement;
  readonly download: HTMLButtonElement;
  readonly close: HTMLButtonElement;
  private readonly fields: HTMLFieldSetElement;
  private readonly submit: HTMLButtonElement;
  private readonly title: HTMLElement;
  private readonly scope: HTMLElement;
  private readonly status: HTMLElement;
  private readonly error: HTMLElement;

  constructor(readonly dialog: HTMLDialogElement) {
    dialog.innerHTML = formMarkup;
    this.form = this.control("form");
    this.format = this.control("#report-export-format");
    this.purpose = this.control("#report-export-purpose");
    this.confirmation = this.control("#report-export-confirm");
    this.check = this.control("#report-export-check");
    this.download = this.control("#report-export-download");
    this.close = this.control("#report-export-close");
    this.fields = this.control("#report-export-fields");
    this.submit = this.control("#report-export-submit");
    this.title = this.control("#report-export-title");
    this.scope = this.control("#report-export-scope");
    this.status = this.control("#report-export-status");
    this.error = this.control("#report-export-error");
  }

  private control<T extends HTMLElement>(selector: string): T {
    const element = this.dialog.querySelector<T>(selector);
    if (!element) throw new Error(`缺少报告导出控件 ${selector}`);
    return element;
  }

  show(scope: string): void {
    this.scope.textContent = scope;
    this.dialog.showModal();
    this.title.focus();
  }

  clear(): void {
    if (this.dialog.open) this.dialog.close();
    this.scope.textContent = this.status.textContent = "";
    this.setFormats([]);
  }

  setFormats(formats: readonly ExportFormat[]): void {
    this.format.replaceChildren(
      ...formats.map((format) => new Option(format.toUpperCase(), format)),
    );
    this.purpose.value = "";
    this.confirmation.checked = false;
    this.clearError();
  }

  restore(operation: ExportOperation): void {
    this.format.value = operation.format;
    this.purpose.value = operation.purpose;
    this.confirmation.checked = true;
  }

  clearError(): void {
    this.error.textContent = "";
    for (const control of [this.format, this.purpose, this.confirmation]) {
      control.removeAttribute("aria-invalid");
      control.removeAttribute("aria-describedby");
    }
  }

  invalid(control: HTMLInputElement | HTMLSelectElement, message: string): void {
    this.clearError();
    control.setAttribute("aria-invalid", "true");
    control.setAttribute("aria-describedby", this.error.id);
    this.error.textContent = message;
    control.focus();
  }

  render(value: ExportDisplay): void {
    const focused = document.activeElement;
    this.fields.hidden = this.submit.hidden = !value.form;
    this.fields.disabled = !value.editable;
    this.submit.textContent = value.pending ? "重试原申请" : "确认申请";
    this.download.hidden = !value.download;
    this.check.hidden = !value.check;
    this.check.textContent = value.check;
    for (const button of [this.submit, this.check, this.download])
      button.setAttribute("aria-disabled", String(value.busy));
    if (this.status.textContent !== value.status) this.status.textContent = value.status;
    if (
      focused &&
      this.dialog.contains(focused) &&
      (focused.closest("[hidden]") || focused.matches(":disabled"))
    )
      this.status.focus();
  }
}
