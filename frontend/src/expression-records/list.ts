import { isTimestamp } from "../member-invitations/primitives.ts";
import { isCategory, listRecords, RecordsError } from "./api.ts";
import type { ExpressionRecord, Filters } from "./api.ts";
import { element, notice, recordRow } from "./view.ts";

const defaultFilters: Filters = { category: null, q: "", start: "", end: "" };

interface Selection {
  readonly childId: string;
  readonly dates: Intl.DateTimeFormat;
}

function isDate(value: string): boolean {
  return value === "" || (/^\d{4}-\d{2}-\d{2}$/.test(value) && isTimestamp(`${value}T00:00:00Z`));
}

export class RecordList {
  private readonly workspace = element("records-workspace");
  private readonly list = element<HTMLUListElement>("record-list");
  private readonly status = element("list-status");
  private readonly action = element<HTMLButtonElement>("load-records");
  private readonly resetButton = element<HTMLButtonElement>("reset-filters");
  private readonly query = element<HTMLInputElement>("record-query");
  private readonly dateForm = element<HTMLFormElement>("date-form");
  private readonly dateToggle = element<HTMLButtonElement>("date-toggle");
  private readonly dateLabel = element("date-label");
  private readonly dateError = element("date-error");
  private readonly start = element<HTMLInputElement>("date-start");
  private readonly end = element<HTMLInputElement>("date-end");
  private readonly categories =
    this.workspace.querySelectorAll<HTMLButtonElement>("[data-category]");
  private selection: Selection | null = null;
  private filters = defaultFilters;
  private request: AbortController | null = null;
  private searchTimer: number | null = null;
  private cursor: string | null = null;
  private cursors = new Set<string>();
  private ids = new Set<string>();
  private composing = false;

  constructor(
    private readonly open: (record: ExpressionRecord, opener: HTMLButtonElement) => void,
    private readonly denied: (error: unknown) => boolean,
  ) {
    element("search-form").addEventListener("submit", (event) => {
      event.preventDefault();
      if (!this.composing) this.filter({});
    });
    this.query.addEventListener("compositionstart", () => {
      this.composing = true;
    });
    this.query.addEventListener("compositionend", () => {
      this.composing = false;
      this.filter({}, 250);
    });
    this.query.addEventListener("input", () => {
      if (!this.composing) this.filter({}, 250);
    });
    this.dateToggle.addEventListener("click", () => {
      this.toggleDate(this.dateForm.hidden === true);
      if (!this.dateForm.hidden) this.start.focus();
    });
    this.dateForm.addEventListener("keydown", (event) => {
      if (event.key === "Escape") this.closeDate();
    });
    this.dateForm.addEventListener("submit", (event) => {
      event.preventDefault();
      this.applyDates();
    });
    this.dateForm.addEventListener("input", () => notice(this.dateError, ""));
    element("date-clear").addEventListener("click", () => {
      this.start.value = this.end.value = "";
      notice(this.dateError, "");
      this.closeDate();
      this.filter({ start: "", end: "" });
    });
    for (const button of this.categories) {
      button.addEventListener("click", () => {
        const value = button.dataset.category;
        this.filter({ category: isCategory(value) ? value : null });
      });
    }
    this.resetButton.addEventListener("click", () => {
      this.resetFilters();
      this.refresh();
      this.query.focus();
    });
    this.action.addEventListener("click", () => void this.load(true));
  }

  bind(selection: Selection | null): void {
    this.selection = selection;
    this.resetFilters();
    this.workspace.hidden = selection === null;
    this.refresh();
  }

  private toggleDate(open: boolean): void {
    this.dateToggle.setAttribute("aria-expanded", String(open));
    this.dateForm.hidden = !open;
  }

  private closeDate(): void {
    this.toggleDate(false);
    this.dateToggle.focus();
  }

  private applyDates(): void {
    const start = this.start.value;
    const end = this.end.value;
    if (!this.start.validity.valid || !this.end.validity.valid || !isDate(start) || !isDate(end)) {
      notice(this.dateError, "请输入有效日期。");
      return;
    }
    if (start && end && start > end) {
      notice(this.dateError, "结束日期须在开始日期当天或之后。");
      this.end.focus();
      return;
    }
    notice(this.dateError, "");
    this.closeDate();
    this.filter({ start, end });
  }

  private resetFilters(): void {
    this.filters = defaultFilters;
    this.query.value = this.start.value = this.end.value = "";
    this.composing = false;
    notice(this.dateError, "");
    this.toggleDate(false);
    this.drawFilters();
  }

  private drawFilters(): void {
    for (const button of this.categories) {
      const pressed = button.dataset.category === (this.filters.category ?? "");
      button.setAttribute("aria-pressed", String(pressed));
    }
    const { start, end } = this.filters;
    this.dateLabel.textContent = start || end ? "日期已筛选" : "日期筛选";
    this.dateToggle.classList.toggle("filtered", !!(start || end));
    this.dateToggle.title =
      start && end ? `${start} 至 ${end}` : start ? `${start} 起` : end ? `截至 ${end}` : "";
  }

  private filter(update: Partial<Filters>, delay = 0): void {
    if (!this.selection) return;
    const next = { ...this.filters, ...update, q: this.query.value.trim() };
    const current = this.filters;
    if (
      next.category === current.category &&
      next.q === current.q &&
      next.start === current.start &&
      next.end === current.end
    ) {
      if (!delay && this.searchTimer !== null) {
        window.clearTimeout(this.searchTimer);
        this.searchTimer = null;
        void this.load();
      }
      return;
    }
    this.filters = next;
    this.drawFilters();
    this.refresh("", delay);
  }

  refresh(feedback = "", delay = 0): void {
    this.request?.abort();
    this.request = null;
    if (this.searchTimer !== null) window.clearTimeout(this.searchTimer);
    this.searchTimer = null;
    this.cursor = null;
    this.cursors.clear();
    this.ids.clear();
    this.list.replaceChildren();
    this.action.hidden = true;
    this.resetButton.hidden = true;
    this.list.removeAttribute("aria-busy");
    notice(this.status, this.selection ? feedback || "正在读取表达记录…" : "");
    if (!this.selection) return;
    if (delay) {
      this.searchTimer = window.setTimeout(() => {
        this.searchTimer = null;
        void this.load();
      }, delay);
      return;
    }
    void this.load(false, feedback);
  }

  private async load(interactive = false, feedback = ""): Promise<void> {
    const selection = this.selection;
    if (!selection || this.request) return;
    const request = new AbortController();
    this.request = request;
    const cursor = this.cursor;
    this.action.disabled = true;
    this.list.setAttribute("aria-busy", "true");
    notice(this.status, feedback || (cursor ? "正在读取下一页…" : "正在读取表达记录…"));
    try {
      const page = await listRecords(selection.childId, this.filters, cursor, request.signal);
      if (this.request !== request) return;
      const next = page.nextCursor;
      if (next && this.cursors.has(next)) throw new RecordsError("分页位置无法核对。", 422);
      if (next) this.cursors.add(next);
      this.cursor = next;

      const rows = document.createDocumentFragment();
      for (const item of page.records) {
        const id = item.recordId.toLowerCase();
        if (this.ids.has(id)) continue;
        this.ids.add(id);
        rows.append(recordRow(item, selection.dates, this.open));
      }
      const first = rows.querySelector("button");
      this.list.append(rows);
      const filtered = Object.values(this.filters).some(Boolean);
      if (this.ids.size) notice(this.status, feedback);
      else {
        const empty = filtered ? "没有符合筛选条件的表达记录。" : "这个孩子还没有表达记录。";
        notice(this.status, feedback ? feedback + empty : empty);
      }
      this.resetButton.hidden = !(this.ids.size === 0 && filtered);
      this.action.hidden = next === null;
      this.action.textContent = "加载下一页";
      if (interactive)
        (
          first ??
          this.list.querySelector<HTMLButtonElement>("li:last-child button") ??
          this.status
        ).focus();
    } catch (error) {
      if (this.request !== request || this.denied(error)) return;
      const message =
        error instanceof RecordsError ? error.message : "暂时无法读取表达记录，请重试。";
      const resetPage = cursor && error instanceof RecordsError && error.status === 422;
      if (resetPage) {
        this.cursor = null;
        this.cursors.clear();
        this.ids.clear();
        this.list.replaceChildren();
      }
      notice(
        this.status,
        feedback + (resetPage ? "分页位置已失效，请从第一页重新读取。" : message),
      );
      this.action.hidden = false;
      this.action.textContent = "重新读取";
    } finally {
      if (this.request === request) {
        this.request = null;
        this.action.disabled = false;
        this.list.removeAttribute("aria-busy");
      }
    }
  }
}
