import type { ActiveInterval } from "./api/sessions.ts";

export class PracticeClock {
  private readonly offset: number;
  private start: number | null = null;
  private intervals: ActiveInterval[] = [];

  constructor(
    startedAt: string,
    serverTime: string | null,
    private readonly observedAt: number,
  ) {
    this.offset = serverTime ? Date.parse(serverTime) - Date.parse(startedAt) : -1;
  }

  setActive(active: boolean): void {
    if (!Number.isSafeInteger(this.offset) || this.offset < 0) return;
    const elapsed = this.offset + performance.now() - this.observedAt;
    if (active) {
      this.start ??= Math.ceil(elapsed);
    } else if (this.start !== null) {
      const endMs = Math.floor(elapsed);
      if (endMs > this.start) this.intervals.push({ startMs: this.start, endMs });
      this.start = null;
    }
  }

  take(): readonly ActiveInterval[] {
    this.setActive(false);
    const intervals = this.intervals;
    this.intervals = [];
    return intervals;
  }
}
