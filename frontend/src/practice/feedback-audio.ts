import { assessmentUploadCeiling } from "../recording-upload/contracts.ts";
import { watchAudioAccess } from "../therapist-assessments/audio/access.ts";
import { audioVolume } from "./settings.ts";
import { boundChild, PracticeError } from "./api/transport.ts";
import type { ChildBinding } from "./api/transport.ts";

export interface ClipRange {
  readonly startMs: number;
  readonly endMs: number;
}

interface Playback {
  readonly kind: "demo" | "own";
  readonly audio: HTMLAudioElement;
  readonly controller: AbortController;
  url?: string;
}

export class FeedbackAudio {
  private active: Playback | null = null;

  constructor(
    private readonly child: ChildBinding,
    private readonly signal: AbortSignal,
    private readonly message: (message: string, audio: Playback["kind"] | null) => void,
  ) {
    signal.addEventListener("abort", () => this.stop(), { once: true });
  }

  demo(source: string): void {
    void this.open("demo", source);
  }

  own(recordingId: string, clip?: ClipRange): void {
    void this.open("own", `/api/v1/recordings/${recordingId}/media?purpose=service`, clip);
  }

  stop(notice = ""): void {
    const run = this.active;
    this.active = null;
    if (run) {
      run.controller.abort();
      run.audio.pause();
      run.audio.removeAttribute("src");
      run.audio.load();
      if (run.url) URL.revokeObjectURL(run.url);
    }
    this.message(notice, null);
  }

  private async open(kind: Playback["kind"], path: string, clip?: ClipRange): Promise<void> {
    if (this.signal.aborted || document.hidden) return;
    if (this.active?.kind === kind && !clip) {
      this.stop("试听已停止。");
      return;
    }
    this.stop();
    const active: Playback = { kind, audio: new Audio(), controller: new AbortController() };
    this.active = active;
    const signal = AbortSignal.any([active.controller.signal, this.signal]);
    const load = AbortSignal.any([signal, AbortSignal.timeout(15_000)]);
    const audio = active.audio;
    this.message("正在打开音频…", kind);
    try {
      const verify = async (check: AbortSignal, onlyCheck: boolean): Promise<Response> => {
        await boundChild(check, this.child);
        const headers = new Headers({ Accept: "audio/wav" });
        if (onlyCheck) headers.set("Range", "bytes=0-0");
        const response = await fetch(path, {
          headers,
          signal: check,
          credentials: "same-origin",
          mode: "same-origin",
          cache: "no-store",
          redirect: "error",
        });
        const length = Number(response.headers.get("Content-Length"));
        if (
          response.status !== (onlyCheck ? 206 : 200) ||
          response.headers.get("Content-Type")?.split(";")[0] !== "audio/wav" ||
          !Number.isSafeInteger(length) ||
          (onlyCheck ? length !== 1 : length < 45 || length > assessmentUploadCeiling.maxBytes)
        ) {
          void response.body?.cancel().catch(() => {});
          throw new PracticeError(
            onlyCheck ? "当前录音的试听权限已无法核对。" : "这段录音暂时无法读取。",
            response.status,
          );
        }
        return response;
      };
      if (kind === "own") {
        const response = await verify(load, false);
        const blob = await response.blob();
        load.throwIfAborted();
        if (blob.size !== Number(response.headers.get("Content-Length")))
          throw new PracticeError("录音读取中断，请重试。");
        active.url = URL.createObjectURL(blob);
        audio.src = active.url;
        void watchAudioAccess(
          signal,
          async (check) => {
            const result = await verify(check, true);
            await result.body?.cancel();
          },
          () => {
            if (this.active === active) this.stop("已停止。录音权限或网络暂时无法核对。");
          },
        );
      } else {
        await boundChild(load, this.child);
        audio.src = path;
      }
      audio.volume = audioVolume(this.child);
      audio.addEventListener(
        "ended",
        () => {
          if (this.active === active) this.stop("试听结束。");
        },
        { signal },
      );
      audio.addEventListener(
        "error",
        () => {
          if (this.active === active)
            this.stop(kind === "own" ? "这段录音暂时无法播放。" : "本题示范暂时无法播放。");
        },
        { signal },
      );
      if (clip) {
        const start = clip.startMs / 1000;
        const end = clip.endMs / 1000;
        const seek = () => {
          if (this.active !== active) return;
          if (start < 0 || end <= start || end > audio.duration + 0.002) {
            this.stop("这个时间段暂时无法试听。");
            return;
          }
          audio.currentTime = start;
        };
        if (audio.readyState >= 1) seek();
        else audio.addEventListener("loadedmetadata", seek, { once: true, signal });
        audio.addEventListener(
          "timeupdate",
          () => {
            if (this.active === active && audio.currentTime >= end) this.stop("片段试听结束。");
          },
          { signal },
        );
      }
      signal.throwIfAborted();
      await audio.play();
      if (this.active === active)
        this.message(
          clip
            ? "正在播放本次录音中的这一段…"
            : kind === "own"
              ? "正在播放本次录音…"
              : "正在播放本题示范…",
          kind,
        );
    } catch (error) {
      if (this.active === active)
        this.stop(
          error instanceof PracticeError
            ? error.message
            : kind === "own"
              ? "本次录音暂时无法播放，请再试一次。"
              : "示范暂时无法播放，可以再次点按。",
        );
    }
  }
}
