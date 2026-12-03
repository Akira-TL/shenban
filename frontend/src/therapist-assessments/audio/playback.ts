import { StandardSpeech } from "../../audio/speech.ts";
import { isUuid } from "../../grants/api/primitives.ts";
import { assessmentUploadCeiling, RecordingError } from "../../recording-upload/contracts.ts";
import { recordingMessage, watchAudioAccess } from "./access.ts";

const labels = { preview: "本次录音", replay: "评估录音", demo: "合成示范" } as const;
type PlaybackKind = keyof typeof labels;
type LoadAudio = (signal: AbortSignal) => Promise<Blob>;
type CheckAccess = (signal: AbortSignal) => Promise<unknown>;

export function assessmentMedia(orgId: string, recordingId: string) {
  async function get(signal: AbortSignal, check: boolean): Promise<Blob> {
    if (!isUuid(orgId) || !isUuid(recordingId)) throw new RecordingError("录音标识有误。");
    const request = AbortSignal.any([signal, AbortSignal.timeout(15_000)]);
    request.throwIfAborted();
    const path = `/api/v1/recordings/${recordingId}/media?purpose=service`;
    const headers = new Headers({ Accept: "audio/wav", "X-Organization-ID": orgId });
    if (check) headers.set("Range", "bytes=0-0");
    const response = await fetch(path, {
      headers,
      signal: request,
      credentials: "same-origin",
      mode: "same-origin",
      redirect: "error",
      cache: "no-store",
    });
    const length = Number(response.headers.get("Content-Length"));
    const type = response.headers.get("Content-Type")?.split(";")[0]?.trim().toLowerCase();
    const validLength = check
      ? length === 1 && /^bytes 0-0\/\d+$/.test(response.headers.get("Content-Range") ?? "")
      : Number.isSafeInteger(length) && length > 44 && length <= assessmentUploadCeiling.maxBytes;
    if (
      request.aborted ||
      response.redirected ||
      response.status !== (check ? 206 : 200) ||
      type !== "audio/wav" ||
      !validLength
    ) {
      void response.body?.cancel().catch(() => {});
      request.throwIfAborted();
      const message = [403, 404, 410].includes(response.status)
        ? "当前机构无权回听这段录音，或录音已不可用。"
        : "暂时无法读取评估录音。";
      throw new RecordingError(message, response.status);
    }
    const blob = await response.blob();
    request.throwIfAborted();
    if (blob.size !== length) throw new RecordingError("评估录音读取中断，请重试。");
    return blob;
  }

  return {
    load: (signal: AbortSignal) => get(signal, false),
    check: (signal: AbortSignal) => get(signal, true),
  };
}

interface Playback {
  readonly kind: PlaybackKind;
  readonly events: AbortController;
  audio?: HTMLAudioElement;
  url?: string;
  timer?: ReturnType<typeof setTimeout>;
  needsGesture: boolean;
}

export class AssessmentPlayback {
  private active: Playback | null = null;
  private readonly speech = new StandardSpeech();
  message = "";

  constructor(private readonly changed: () => void) {}

  get kind(): PlaybackKind | null {
    return this.active?.kind ?? null;
  }

  get needsGesture(): boolean {
    return this.active?.needsGesture ?? false;
  }

  stop(message = ""): void {
    const run = this.active;
    this.active = null;
    if (run) {
      run.events.abort();
      clearTimeout(run.timer);
      if (run.kind === "demo") this.speech.stop();
      if (run.audio) {
        run.audio.pause();
        run.audio.removeAttribute("src");
        run.audio.load();
      }
      if (run.url) URL.revokeObjectURL(run.url);
    }
    this.show(message);
  }

  private show(message: string): void {
    this.message = message;
    this.changed();
  }

  private begin(kind: PlaybackKind): Playback {
    this.stop();
    const run: Playback = { kind, events: new AbortController(), needsGesture: false };
    this.active = run;
    run.timer = setTimeout(() => this.stop(`${labels[kind]}播放等待超时。`), 60_000);
    return run;
  }

  private async play(run: Playback): Promise<void> {
    if (!run.audio || this.active !== run) return;
    const label = labels[run.kind];
    run.needsGesture = false;
    this.show(`正在开始播放${label}…`);
    try {
      await run.audio.play();
      if (this.active !== run) return;
      clearTimeout(run.timer);
      run.timer = setTimeout(
        () => this.stop(`${label}播放已中断。`),
        assessmentUploadCeiling.maxDurationMs + 5000,
      );
      this.show(`正在播放${label}`);
    } catch (error) {
      if (this.active !== run) return;
      if (error instanceof DOMException && error.name === "NotAllowedError") {
        run.needsGesture = true;
        this.show(`${label}已就绪，请再次点按播放。`);
      } else {
        this.stop(`${label}暂时无法播放，请重试。`);
      }
    }
  }

  async toggle(kind: "preview" | "replay", load: LoadAudio, check: CheckAccess): Promise<void> {
    const label = labels[kind];
    if (this.active?.kind === kind) {
      if (this.active.needsGesture) await this.play(this.active);
      else this.stop(`已停止${label}。`);
      return;
    }
    const run = this.begin(kind);
    this.show(`正在读取${label}…`);
    try {
      const blob = await load(run.events.signal);
      if (this.active !== run) return;
      const audio = new Audio();
      run.audio = audio;
      run.url = URL.createObjectURL(blob);
      audio.addEventListener("ended", () => this.stop(`${label}播放结束。`), run.events);
      audio.addEventListener("error", () => this.stop(`${label}播放失败。`), run.events);
      audio.addEventListener(
        "pause",
        () => {
          if (audio.paused && !audio.ended && !run.needsGesture) this.stop(`${label}播放已中断。`);
        },
        run.events,
      );
      audio.src = run.url;
      void watchAudioAccess(run.events.signal, check, (error) => {
        if (this.active === run)
          this.stop(recordingMessage(error, `${label}权限无法核对，已停止。`));
      });
      await this.play(run);
    } catch (error) {
      if (this.active === run) this.stop(recordingMessage(error, `暂时无法读取${label}。`));
    }
  }

  async toggleDemo(text: string): Promise<void> {
    if (this.kind === "demo") {
      this.stop("已停止合成示范。");
      return;
    }
    const run = this.begin("demo");
    this.show("合成示范使用本机中文语音。");
    try {
      await this.speech.play(
        text,
        () => {
          if (this.active === run) this.stop("合成示范播放结束。");
        },
        () => {
          if (this.active === run) this.stop("合成示范无法播放，请检查本机语音设置。");
        },
      );
    } catch {
      if (this.active === run) this.stop("当前设备没有可用的本机中文语音，无法播放合成示范。");
    }
  }
}
