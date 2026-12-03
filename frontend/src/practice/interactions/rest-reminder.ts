import type { PracticeClock } from "../clock.ts";

export class PracticeRestReminder {
  private base = 0;
  private due = false;
  private timer: ReturnType<typeof setTimeout> | undefined;

  constructor(
    private readonly clock: PracticeClock,
    private readonly minutes: number,
    private readonly canNotify: () => boolean,
    private readonly notify: () => void,
  ) {}

  get message(): string {
    return this.due ? "到你设置的休息时间了，可以点右上角休息。" : "";
  }

  update(active: boolean): void {
    if (!active || this.due) {
      this.stop();
      return;
    }
    if (this.timer !== undefined) return;
    const remaining = this.minutes * 60_000 - (this.clock.elapsedActiveMs - this.base);
    this.timer = setTimeout(
      () => {
        this.timer = undefined;
        if (!this.canNotify()) return;
        this.due = true;
        this.notify();
      },
      Math.max(0, remaining),
    );
  }

  reset(): void {
    this.base = this.clock.elapsedActiveMs;
    this.due = false;
  }

  stop(): void {
    clearTimeout(this.timer);
    this.timer = undefined;
  }
}
