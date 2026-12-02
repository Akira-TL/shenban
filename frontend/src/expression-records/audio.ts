import { browserRequest, RecordsError } from "./api.ts";
import type { ExpressionRecord } from "./api.ts";

export function originalAudioPath(record: ExpressionRecord): string | null {
  if (!record.recordingId) return null;
  const path = `/api/v1/recordings/${record.recordingId}/media?purpose=service`;
  return record.audioUrl === path ? path : null;
}

type AudioPhase = "idle" | "loading" | "ready" | "playing";

interface AudioRun {
  readonly controller: AbortController;
  element: HTMLAudioElement | null;
  url: string | null;
}

export class OriginalAudio {
  private run: AudioRun | null = null;
  private phase: AudioPhase = "idle";

  constructor(
    private readonly changed: (phase: AudioPhase, message: string) => void,
    private readonly denied: (error: unknown) => boolean,
  ) {}

  private show(phase: AudioPhase, message = ""): void {
    this.phase = phase;
    this.changed(phase, message);
  }

  stop(message = ""): void {
    const run = this.run;
    this.run = null;
    if (run) {
      run.controller.abort();
      if (run.element) {
        run.element.pause();
        run.element.removeAttribute("src");
        run.element.load();
      }
      if (run.url) URL.revokeObjectURL(run.url);
    }
    this.show("idle", message);
  }

  private async play(run: AudioRun): Promise<void> {
    const audio = run.element;
    if (!audio || this.run !== run) return;
    this.show("loading", "正在开始播放…");
    try {
      await audio.play();
      if (this.run === run) this.show("playing", "正在播放原音");
    } catch (error) {
      if (this.run !== run) return;
      if (error instanceof DOMException && error.name === "NotAllowedError") {
        this.show("ready", "原音已就绪，请再次点按播放。");
        return;
      }
      this.stop("暂时无法播放原音，请重试。");
    }
  }

  async toggle(path: string): Promise<void> {
    const existing = this.run;
    if (existing) {
      if (this.phase === "ready") await this.play(existing);
      else this.stop("已停止原音");
      return;
    }

    const controller = new AbortController();
    const run: AudioRun = { controller, element: null, url: null };
    this.run = run;
    this.show("loading", "正在读取原音…");
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(25_000)]);
    try {
      const headers = new Headers({ Accept: "audio/*" });
      const response = await browserRequest(path, signal, headers);
      if (response.status !== 200 || !response.headers.get("Content-Type")?.startsWith("audio/")) {
        void response.body?.cancel().catch(() => {});
        throw new RecordsError("暂时无法读取原音，请重试。");
      }
      const blob = await response.blob();
      if (this.run !== run) return;
      signal.throwIfAborted();
      if (!blob.size) throw new RecordsError("暂时无法读取原音，请重试。");

      const audio = new Audio();
      run.element = audio;
      run.url = URL.createObjectURL(blob);
      const events = { signal: controller.signal };
      audio.addEventListener("ended", () => this.stop("播放结束"), events);
      audio.addEventListener("error", () => this.stop("暂时无法播放原音，请重试。"), events);
      audio.addEventListener(
        "pause",
        () => {
          if (this.phase === "playing" && !audio.ended) this.stop("原音播放已中断");
        },
        events,
      );
      audio.src = run.url;
      await this.play(run);
    } catch (error) {
      if (this.run !== run || this.denied(error)) return;
      this.stop("暂时无法读取原音，请重试。");
    }
  }
}
