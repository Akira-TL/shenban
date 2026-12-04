import { StandardSpeech } from "../audio/speech.ts";
import { errorStatus } from "../parent-overview/access.ts";
import { watchAudioAccess } from "../therapist-assessments/audio/access.ts";
import {
  accessDenied,
  AnalysisError,
  audioLabels,
  readAudio,
  readSyntheticReference,
  type AudioClip,
  type ExampleClip,
  type SyntheticClip,
} from "./api.ts";

interface Playback {
  readonly clip: ExampleClip;
  readonly control: (stoppable: boolean) => void;
  readonly controller: AbortController;
  audio: HTMLAudioElement | null;
  url: string | null;
  needsGesture: boolean;
}

export class AnalysisAudio {
  private active: Playback | null = null;
  private readonly speech = new StandardSpeech();
  private readonly status: (message: string) => void;
  private readonly denied: (status: number, clip: ExampleClip) => void;

  constructor(
    status: (message: string) => void,
    denied: (status: number, clip: ExampleClip) => void,
  ) {
    this.status = status;
    this.denied = denied;
  }

  stop(message = ""): void {
    const active = this.active;
    this.active = null;
    if (active) {
      active.controller.abort();
      if (active.clip.kind === "synthetic") this.speech.stop();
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

  async toggle(clip: ExampleClip, control: Playback["control"]): Promise<void> {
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
    if (clip.kind === "synthetic") await this.playSynthetic(run, clip);
    else await this.openAudio(run, clip);
  }

  private async playSynthetic(run: Playback, clip: SyntheticClip): Promise<void> {
    const { signal } = run.controller;
    const verify = (request: AbortSignal) => readSyntheticReference(clip, request);
    this.status("正在核对合成参考音…");
    let text: string;
    try {
      text = await verify(signal);
    } catch (error) {
      this.readFailed(run, error);
      return;
    }
    if (this.active !== run) return;
    this.status("正在等待设备开始播放合成参考音…");
    void watchAudioAccess(signal, verify, (error) => this.readFailed(run, error));
    const finish = (message: string): void => {
      if (this.active === run) this.stop(message);
    };
    try {
      await this.speech.play(
        text,
        () => finish("合成参考音播放结束"),
        () => finish("合成参考音暂时无法播放，请重试。"),
        () => {
          if (this.active === run) this.status("正在播放合成参考音");
        },
      );
    } catch {
      finish("当前设备暂时无法播放本地合成参考音。");
    }
  }

  private async openAudio(run: Playback, clip: AudioClip): Promise<void> {
    const { signal } = run.controller;
    const label = audioLabels[clip.kind];
    this.status(`正在读取${label}…`);
    try {
      const blob = await readAudio(clip, signal);
      if (this.active !== run) return;
      const audio = new Audio();
      run.audio = audio;
      run.url = URL.createObjectURL(blob);
      const events = { signal };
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
      this.readFailed(run, error);
    }
  }

  private readFailed(run: Playback, error: unknown): void {
    if (this.active !== run) return;
    const { clip } = run;
    const status = error instanceof AnalysisError ? error.status : errorStatus(error);
    if (status === 401 || accessDenied(status) || (status === 409 && clip.kind === "synthetic")) {
      this.stop();
      this.denied(status, clip);
    } else {
      this.stop(`暂时无法读取${audioLabels[clip.kind]}，请重试。`);
    }
  }
}
