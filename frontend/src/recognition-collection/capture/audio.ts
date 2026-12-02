interface Playback {
  readonly audio: HTMLAudioElement;
  readonly path: string;
  readonly events: AbortController;
  readonly play: () => void;
  readonly pause: () => void;
  paused: boolean;
}

export class CaptureAudio {
  private run: Playback | null = null;
  private timeout: ReturnType<typeof setTimeout> | undefined;
  message = "";

  constructor(
    private readonly changed: () => void,
    private readonly failed: () => void,
  ) {}

  get active(): string | null {
    return this.run?.path ?? null;
  }

  get paused(): boolean {
    return this.run?.paused ?? false;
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

  toggle(path: string, label: string, repeat: "stop" | "pause" = "stop"): void {
    const previous = this.run;
    if (repeat === "pause" && previous?.path === path) {
      if (previous.paused) previous.play();
      else previous.pause();
      return;
    }
    const playing = previous?.path === path;
    this.stop();
    if (playing) {
      this.changed();
      return;
    }
    let attempt = 0;
    const run: Playback = {
      audio: new Audio(),
      path,
      events: new AbortController(),
      paused: false,
      play: () => play(),
      pause: () => pause(),
    };
    this.run = run;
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
    const play = () => {
      const current = ++attempt;
      run.paused = false;
      this.message = `正在读取${label}…`;
      timeout();
      this.changed();
      void audio.play().catch(() => {
        if (current === attempt) finish(`${label}未能开始播放，请重试。`, true);
      });
    };
    const pause = () => {
      attempt++;
      run.paused = true;
      clearTimeout(this.timeout);
      audio.pause();
      this.message = `已暂停${label}`;
      this.changed();
    };
    audio.addEventListener("ended", () => finish(), events);
    audio.addEventListener("error", () => finish(`${label}暂时无法播放，请重试。`, true), events);
    audio.addEventListener(
      "pause",
      () => {
        if (audio.paused && !audio.ended && !run.paused) finish("播放已停止。");
      },
      events,
    );
    audio.addEventListener(
      "waiting",
      () => {
        if (run.paused) return;
        this.message = `正在缓冲${label}…`;
        this.changed();
        timeout();
      },
      events,
    );
    audio.addEventListener(
      "playing",
      () => {
        if (run.paused) return;
        clearTimeout(this.timeout);
        this.message = `正在播放${label}`;
        this.changed();
      },
      events,
    );
    audio.src = path;
    play();
  }
}
