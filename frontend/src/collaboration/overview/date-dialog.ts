import type { Period } from "../../parent-overview/contracts.ts";
import { type DateIssue, validateDates } from "../../parent-trends/dates.ts";
import { control } from "../../plans/navigation.ts";

export type Dates = Pick<Period, "start" | "end">;

export class DateDialog {
  private readonly dialog = control("overview-date-dialog", HTMLDialogElement);
  private readonly form = control("overview-date-form", HTMLFormElement);
  private readonly start = control("overview-start", HTMLInputElement);
  private readonly end = control("overview-end", HTMLInputElement);
  private readonly feedback = control("overview-date-error", HTMLElement);
  private readonly zone = control("overview-date-zone", HTMLElement);

  constructor(trigger: HTMLButtonElement, apply: (dates: Dates) => void) {
    this.form.addEventListener("submit", (event) => {
      event.preventDefault();
      const dates = { start: this.start.value, end: this.end.value };
      const issue = validateDates(dates.start, dates.end);
      if (issue) {
        this.error(issue);
        (issue.field === "end" ? this.end : this.start).focus();
        return;
      }
      apply(dates);
      this.close();
    });
    this.form.addEventListener("input", () => this.error());
    control("overview-date-cancel", HTMLButtonElement).addEventListener("click", () =>
      this.close(),
    );
    this.dialog.addEventListener("close", () => {
      if (!this.dialog.open && trigger.getClientRects().length > 0) trigger.focus();
    });
  }

  show(dates: Dates, timezone: string, issue?: DateIssue): void {
    if (this.dialog.open) return;
    this.start.value = dates.start;
    this.end.value = dates.end;
    this.zone.textContent = `统计时区 ${timezone}`;
    this.error(issue);
    this.dialog.showModal();
    (issue?.field === "end" ? this.end : this.start).focus();
  }

  close(): void {
    if (this.dialog.open) this.dialog.close();
  }

  private error(issue?: DateIssue): void {
    this.feedback.textContent = issue?.message ?? "";
    for (const [name, input] of [
      ["start", this.start],
      ["end", this.end],
    ] as const) {
      if (issue?.field === name || issue?.field === "both") {
        input.setAttribute("aria-invalid", "true");
        input.setAttribute("aria-describedby", this.feedback.id);
      } else {
        input.removeAttribute("aria-invalid");
        input.removeAttribute("aria-describedby");
      }
    }
  }
}
