type DemoResult = "completed" | "stopped" | "failed";

export class Demonstration {
  private readonly audio = new Audio();
  private readonly events = new AbortController();
  private timer: ReturnType<typeof setTimeout> | undefined;
  playing = false;

  constructor(
    readonly rate: number,
    private readonly started: () => void,
    private readonly finished: (result: DemoResult) => void,
  ) {}

  play(url: string, volume?: number): void {
    const { audio } = this;
    const events = { signal: this.events.signal };
    audio.addEventListener(
      "playing",
      () => {
        clearTimeout(this.timer);
        this.playing = true;
        this.started();
      },
      events,
    );
    audio.addEventListener("ended", () => this.finished("completed"), events);
    audio.addEventListener("pause", () => this.finished("stopped"), events);
    audio.addEventListener("error", () => this.finished("failed"), events);
    if (volume !== undefined) {
      const wait = () => {
        clearTimeout(this.timer);
        this.timer = setTimeout(() => this.finished("failed"), 12_000);
      };
      audio.addEventListener("waiting", wait, events);
      audio.volume = volume;
      wait();
    }
    audio.src = url;
    audio.playbackRate = this.rate;
    void audio.play().catch(() => this.finished("failed"));
  }

  stop(): void {
    this.events.abort();
    clearTimeout(this.timer);
    this.audio.pause();
    this.audio.removeAttribute("src");
    this.audio.load();
  }
}
