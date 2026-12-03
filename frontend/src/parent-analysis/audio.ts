import { accessDenied, AnalysisError, audioLabels, readAudio, type AudioClip } from "./api.ts";

interface Playback {
  readonly clip: AudioClip;
  readonly control: (stoppable: boolean) => void;
  readonly controller: AbortController;
  audio: HTMLAudioElement | null;
  url: string | null;
  needsGesture: boolean;
}

export class AnalysisAudio {
  private active: Playback | null = null;
  private readonly status: (message: string) => void;
  private readonly denied: (status: number, clip: AudioClip) => void;

  constructor(
    status: (message: string) => void,
    denied: (status: number, clip: AudioClip) => void,
  ) {
    this.status = status;
    this.denied = denied;
  }

  stop(message = ""): void {
    const active = this.active;
    this.active = null;
    if (active) {
      active.controller.abort();
      if (active.audio) {
        active.audio.pause();
        active.audio.removeAttribute("src");
        active.audio.load();
      }
      if (active.url) URL.revokeObjectURL(active.url);
      active.control(false);
    }
    this.status(message);
  }

  private async play(run: Playback): Promise<void> {
    if (this.active !== run || !run.audio) return;
    const label = audioLabels[run.clip.kind];
    run.needsGesture = false;
    run.control(true);
    this.status(`正在开始播放${label}…`);
    try {
      await run.audio.play();
      if (this.active === run) this.status(`正在播放${label}`);
    } catch (error) {
      if (this.active !== run) return;
      if (error instanceof DOMException && error.name === "NotAllowedError") {
        run.needsGesture = true;
        run.control(false);
        this.status(`${label}已就绪，请再次点按播放。`);
      } else {
        this.stop(`${label}暂时无法播放，请重试。`);
      }
    }
  }

  async toggle(clip: AudioClip, control: Playback["control"]): Promise<void> {
    const label = audioLabels[clip.kind];
    if (this.active?.clip === clip) {
      if (this.active.needsGesture) await this.play(this.active);
      else this.stop(`已停止${label}`);
      return;
    }

    this.stop();
    const controller = new AbortController();
    const run: Playback = {
      clip,
      control,
      controller,
      audio: null,
      url: null,
      needsGesture: false,
    };
    this.active = run;
    control(true);
    this.status(`正在读取${label}…`);
    try {
      const blob = await readAudio(clip, controller.signal);
      if (this.active !== run) return;
      const audio = new Audio();
      run.audio = audio;
      run.url = URL.createObjectURL(blob);
      const events = { signal: controller.signal };
      audio.addEventListener("ended", () => this.stop(`${label}播放结束`), events);
      audio.addEventListener("error", () => this.stop(`${label}暂时无法播放，请重试。`), events);
      audio.addEventListener(
        "pause",
        () => {
          if (!audio.ended && !run.needsGesture) this.stop(`${label}播放已中断。`);
        },
        events,
      );
      audio.src = run.url;
      await this.play(run);
    } catch (error) {
      if (this.active !== run) return;
      const status = error instanceof AnalysisError ? error.status : 0;
      if (status === 401 || accessDenied(status)) {
        this.stop();
        this.denied(status, clip);
      } else {
        this.stop(`暂时无法读取${label}，请重试。`);
      }
    }
  }
}
