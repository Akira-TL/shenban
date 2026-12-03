import { RECORDING_RATE } from "../audio/wav.ts";
import { assessmentUploadCeiling } from "../recording-upload/contracts.ts";
import { watchAudioAccess } from "../therapist-assessments/audio/access.ts";
import { audioVolume } from "./settings.ts";
import { boundChild, PracticeError } from "./api/transport.ts";
import type { ChildBinding } from "./api/transport.ts";

export interface ClipRange {
  readonly startMs: number;
  readonly endMs: number;
}

type AudioKind = "demo" | "own" | "syllable";

interface AudioSource {
  readonly kind: AudioKind;
  readonly path: string;
  readonly clip?: ClipRange;
}

interface Playback {
  readonly source: AudioSource;
  readonly audio: HTMLAudioElement;
  readonly controller: AbortController;
  url?: string;
  finishing: boolean;
}

const courseAudioLimit = 32 * 1024 * 1024;
const audioText = {
  demo: { unavailable: "本题示范暂时无法播放。", playing: "正在播放本题示范…" },
  own: { unavailable: "这段录音暂时无法播放。", playing: "正在播放本次录音…" },
  syllable: {
    unavailable: "这个音节的已审核示范暂时无法播放。",
    playing: "正在播放音节标准示范…",
  },
} as const;

async function readWave(
  path: string,
  kind: Exclude<AudioKind, "demo">,
  signal: AbortSignal,
  check = false,
): Promise<Response> {
  const headers = new Headers({ Accept: "audio/wav" });
  const range = check && kind === "own";
  if (range) headers.set("Range", "bytes=0-0");
  const response = await fetch(path, {
    method: check && kind === "syllable" ? "HEAD" : "GET",
    headers,
    signal,
    credentials: "same-origin",
    mode: "same-origin",
    cache: "no-store",
    redirect: "error",
  });
  const length = Number(response.headers.get("Content-Length"));
  const limit = kind === "own" ? assessmentUploadCeiling.maxBytes : courseAudioLimit;
  if (
    response.status !== (range ? 206 : 200) ||
    response.headers.get("Content-Type")?.split(";")[0] !== "audio/wav" ||
    !Number.isSafeInteger(length) ||
    (range ? length !== 1 : length < 45 || length > limit)
  ) {
    void response.body?.cancel().catch(() => {});
    throw new PracticeError(audioText[kind].unavailable, response.status);
  }
  return response;
}

async function recordingClip(wave: Blob, clip: ClipRange): Promise<Blob> {
  const headerSize = 44;
  const header = await wave.slice(0, headerSize).arrayBuffer();
  const pcm = new DataView(header);
  const format = new TextDecoder();
  const chunk = (offset: number) => format.decode(new Uint8Array(header, offset, 4));
  const frameCount = (wave.size - headerSize) / 2;
  const framesPerMs = RECORDING_RATE / 1000;
  const start = clip.startMs * framesPerMs;
  const end = Math.min(clip.endMs * framesPerMs, frameCount);
  if (
    chunk(0) !== "RIFF" ||
    chunk(8) !== "WAVE" ||
    chunk(12) !== "fmt " ||
    pcm.getUint32(16, true) !== 16 ||
    pcm.getUint16(20, true) !== 1 ||
    pcm.getUint16(22, true) !== 1 ||
    pcm.getUint32(24, true) !== RECORDING_RATE ||
    pcm.getUint16(34, true) !== 16 ||
    chunk(36) !== "data" ||
    pcm.getUint32(40, true) !== frameCount * 2 ||
    !Number.isInteger(frameCount) ||
    start < 0 ||
    start >= end ||
    clip.endMs > Math.round(frameCount / framesPerMs)
  )
    throw new PracticeError("这个时间段暂时无法试听。");
  const byteLength = (end - start) * 2;
  pcm.setUint32(4, headerSize - 8 + byteLength, true);
  pcm.setUint32(40, byteLength, true);
  return new Blob([header, wave.slice(headerSize + 2 * start, headerSize + 2 * end)], {
    type: "audio/wav",
  });
}

export class FeedbackAudio {
  private active: Playback | null = null;

  constructor(
    private readonly child: ChildBinding,
    private readonly signal: AbortSignal,
    private readonly message: (message: string, audio: AudioKind | null) => void,
  ) {
    signal.addEventListener("abort", () => this.stop(), { once: true });
    document.addEventListener(
      "visibilitychange",
      () => {
        if (document.hidden && this.active) this.stop("试听已停止。");
      },
      { signal },
    );
  }

  demo(source: string): void {
    void this.open({ kind: "demo", path: source });
  }

  syllable(source: string): void {
    void this.open({ kind: "syllable", path: source });
  }

  own(recordingId: string, clip?: ClipRange): void {
    void this.open({
      kind: "own",
      path: `/api/v1/recordings/${recordingId}/media?purpose=service`,
      clip,
    });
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

  private async verify(source: AudioSource, signal: AbortSignal): Promise<void> {
    await boundChild(signal, this.child);
    if (source.kind === "demo") return;
    const proof = await readWave(source.path, source.kind, signal, true);
    await proof.body?.cancel();
  }

  private async finish(run: Playback, signal: AbortSignal, notice: string): Promise<void> {
    if (this.active !== run || run.finishing) return;
    run.finishing = true;
    run.audio.pause();
    try {
      await this.verify(run.source, AbortSignal.any([signal, AbortSignal.timeout(15000)]));
      if (this.active === run) this.stop(notice);
    } catch {
      if (this.active === run) this.stop("已停止。试听权限或网络暂时无法核对。");
    }
  }

  private async open(source: AudioSource): Promise<void> {
    if (this.signal.aborted || document.hidden) return;
    const { kind, clip } = source;
    const prior = this.active?.source;
    if (
      prior?.path === source.path &&
      prior.clip?.startMs === clip?.startMs &&
      prior.clip?.endMs === clip?.endMs
    ) {
      this.stop("试听已停止。");
      return;
    }
    this.stop();
    const active: Playback = {
      source,
      audio: new Audio(),
      controller: new AbortController(),
      finishing: false,
    };
    this.active = active;
    const signal = AbortSignal.any([active.controller.signal, this.signal]);
    const load = AbortSignal.any([signal, AbortSignal.timeout(15_000)]);
    const audio = active.audio;
    this.message("正在打开音频…", kind);
    try {
      await boundChild(load, this.child);
      if (kind === "demo") {
        audio.src = source.path;
      } else {
        const response = await readWave(source.path, kind, load);
        const blob = await response.blob();
        load.throwIfAborted();
        if (blob.size !== Number(response.headers.get("Content-Length")))
          throw new PracticeError("音频读取中断，请重试。");
        const playable = clip ? await recordingClip(blob, clip) : blob;
        await this.verify(source, load);
        load.throwIfAborted();
        active.url = URL.createObjectURL(playable);
        audio.src = active.url;
      }
      audio.volume = audioVolume(this.child);
      audio.addEventListener(
        "ended",
        () => void this.finish(active, signal, clip ? "片段试听结束。" : "试听结束。"),
        { signal },
      );
      audio.addEventListener(
        "error",
        () => {
          if (this.active === active) this.stop(audioText[kind].unavailable);
        },
        { signal },
      );
      await audio.play();
      if (this.active !== active || active.finishing) return;
      this.message(clip ? "正在播放本次录音中的这一段…" : audioText[kind].playing, kind);
      void watchAudioAccess(
        signal,
        (check) => this.verify(source, check),
        () => {
          if (this.active === active) this.stop("已停止。试听权限或网络暂时无法核对。");
        },
      );
    } catch (error) {
      if (this.active === active)
        this.stop(error instanceof PracticeError ? error.message : audioText[kind].unavailable);
    }
  }
}
