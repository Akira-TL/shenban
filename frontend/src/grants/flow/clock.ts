export class FamilyClock {
  private serverTime = Date.now();
  private observedAt = performance.now();
  private known = false;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private readonly expired: () => void;

  constructor(expired: () => void) {
    this.expired = expired;
  }

  now(): number {
    return this.serverTime + performance.now() - this.observedAt;
  }

  observe(value: string): void {
    this.serverTime = this.known ? Math.max(this.now(), Date.parse(value)) : Date.parse(value);
    this.observedAt = performance.now();
    this.known = true;
  }

  cancel(): void {
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
  }

  arm(deadlines: readonly (string | null)[]): void {
    this.cancel();
    const times = deadlines
      .filter((value): value is string => value !== null)
      .map(Date.parse)
      .filter((value) => value > this.now());
    const next = Math.min(...times);
    if (Number.isFinite(next))
      this.timer = setTimeout(
        this.expired,
        Math.min(Math.max(0, next - this.now() + 50), 2147483647),
      );
  }
}
