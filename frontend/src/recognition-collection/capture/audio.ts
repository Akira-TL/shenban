export class CaptureAudio {
  private run: { audio: HTMLAudioElement; path: string; events: AbortController } | null = null;
  private timeout: ReturnType<typeof setTimeout> | undefined;
  message = "";

  constructor(
    private readonly changed: () => void,
    private readonly failed: () => void,
  ) {}

  get active(): string | null {
    return this.run?.path ?? null;
  }

  stop(): void {
    if (!this.run) {
      this.message = "";
      return;
    }
    const { audio, events } = this.run;
    this.run = null;
    this.message = "";
    clearTimeout(this.timeout);
    events.abort();
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
  }

  toggle(path: string, label: string): void {
    const playing = this.active === path;
    this.stop();
    if (playing) {
      this.changed();
      return;
    }
    const run = { audio: new Audio(), path, events: new AbortController() };
    this.run = run;
    this.message = `正在读取${label}…`;
    this.changed();
    const finish = (message = "", failed = false) => {
      if (this.run !== run) return;
      this.stop();
      this.message = message;
      this.changed();
      if (failed) this.failed();
    };
    const { audio, events } = run;
    audio.preload = "none";
    const timeout = () => {
      clearTimeout(this.timeout);
      this.timeout = setTimeout(() => finish(`读取${label}超时，请重试。`, true), 15_000);
    };
    audio.addEventListener("ended", () => finish(), events);
    audio.addEventListener("error", () => finish(`${label}暂时无法播放，请重试。`, true), events);
    audio.addEventListener(
      "pause",
      () => {
        if (!audio.ended) finish("播放已停止。");
      },
      events,
    );
    audio.addEventListener(
      "waiting",
      () => {
        this.message = `正在缓冲${label}…`;
        this.changed();
        timeout();
      },
      events,
    );
    audio.addEventListener(
      "playing",
      () => {
        clearTimeout(this.timeout);
        this.message = `正在播放${label}`;
        this.changed();
      },
      events,
    );
    timeout();
    audio.src = path;
    void audio.play().catch(() => finish(`${label}未能开始播放，请重试。`, true));
  }
}
