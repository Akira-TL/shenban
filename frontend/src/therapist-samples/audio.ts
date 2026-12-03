import { assessmentUploadCeiling } from "../recording-upload/contracts.ts";
import { watchAudioAccess } from "../therapist-assessments/audio/access.ts";
import { checkMetadata, mediaBytes, SampleError } from "./api.ts";
import type { Scope } from "./api.ts";
import type { AvailableMedia, Detail } from "./contracts.ts";
import { button, element, labelled, live } from "./elements.ts";

export interface TimeRange {
  readonly startMs: number;
  readonly endMs: number;
}

interface Playback {
  readonly context: AudioContext;
  readonly controller: AbortController;
  source?: AudioBufferSourceNode;
}

const mediaMessages = {
  available: "点按后读取授权原音。",
  forbidden: "当前机构范围没有这段原音的访问权限。",
  missing: "原始录音文件当前缺失。",
  expired: "原始录音的保留期限已结束。",
  unavailable: "暂时无法核对原始录音状态。",
} as const;

function waveform(canvas: HTMLCanvasElement, buffer: AudioBuffer, slice?: TimeRange): void {
  const context = canvas.getContext("2d");
  if (!context) return;
  const samples = buffer.getChannelData(0);
  const { width, height } = canvas;
  const middle = height / 2;
  context.clearRect(0, 0, width, height);
  if (slice) {
    context.fillStyle = "#d9e3ff";
    const start = (slice.startMs / (buffer.duration * 1000)) * width;
    const end = (slice.endMs / (buffer.duration * 1000)) * width;
    context.fillRect(start, 0, end - start, height);
  }
  context.strokeStyle = "#4260b3";
  context.beginPath();
  for (let x = 0; x < width; x += 2) {
    const start = Math.floor((x / width) * samples.length);
    const end = Math.floor(((x + 2) / width) * samples.length);
    let low = 0;
    let high = 0;
    for (let index = start; index < end; index++) {
      low = Math.min(low, samples[index] ?? 0);
      high = Math.max(high, samples[index] ?? 0);
    }
    context.moveTo(x, middle - high * middle);
    context.lineTo(x, middle - low * middle + 0.5);
  }
  context.stroke();
}

export class SampleAudio {
  readonly view = element("section", "", "sample-audio");
  private readonly message: HTMLParagraphElement;
  private readonly canvas = element("canvas");
  private readonly stopButton: HTMLButtonElement;
  private run: Playback | null = null;

  constructor(
    private readonly scope: Scope,
    private readonly detail: Detail,
    private readonly checkSession: (signal: AbortSignal) => Promise<unknown>,
    private readonly accessChanged: (error: SampleError) => void,
    slices: boolean,
  ) {
    const media = detail.mediaAccess;
    this.message = live(mediaMessages[media.status]);
    this.stopButton = button("停止试听", () => this.stop("已停止原音。"));
    this.stopButton.hidden = true;
    this.canvas.hidden = true;
    this.canvas.width = 680;
    this.canvas.height = 114;
    this.canvas.setAttribute("role", "img");
    this.canvas.setAttribute("aria-label", "根据本次原音绘制的振幅变化");
    this.view.append(element("h3", "原始录音"), this.message);
    if (media.status !== "available") return;
    const actions = element("div", "", "sample-actions");
    actions.append(
      button("试听原始录音", () => void this.open(media, true)),
      button("查看波形", () => void this.open(media, false)),
      this.stopButton,
    );
    this.view.append(actions, this.canvas);
    if (slices) this.view.append(this.rangeInputs(media));
  }

  play(range: TimeRange): void {
    const media = this.detail.mediaAccess;
    if (media.status === "available") void this.open(media, true, range);
  }

  stop(message?: string): void {
    const run = this.run;
    this.run = null;
    if (run) {
      run.controller.abort();
      if (run.source) {
        run.source.onended = null;
        run.source.stop();
        run.source.disconnect();
      }
      if (run.context.state !== "closed") void run.context.close().catch(() => {});
    }
    this.stopButton.hidden = true;
    this.canvas.hidden = true;
    this.canvas.getContext("2d")?.clearRect(0, 0, this.canvas.width, this.canvas.height);
    this.message.textContent = message ?? mediaMessages[this.detail.mediaAccess.status];
  }

  private rangeInputs(media: AvailableMedia): HTMLElement {
    const form = element("form", "", "sample-slice");
    const start = element("input");
    const end = element("input");
    for (const input of [start, end]) {
      input.type = "number";
      input.min = "0";
      input.max = String(media.durationMs / 1000);
      input.step = "0.001";
      input.required = true;
    }
    start.value = "0";
    end.value = end.max;
    const play = element("button", "试听所选时间段", "plan-button");
    play.type = "submit";
    form.append(labelled("开始（秒）", start), labelled("结束（秒）", end), play);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      this.play({
        startMs: Math.round(start.valueAsNumber * 1000),
        endMs: Math.round(end.valueAsNumber * 1000),
      });
    });
    return form;
  }

  private async open(media: AvailableMedia, play: boolean, range?: TimeRange): Promise<void> {
    if (
      range &&
      (!Number.isInteger(range.startMs) ||
        !Number.isInteger(range.endMs) ||
        range.startMs < 0 ||
        range.startMs >= range.endMs ||
        range.endMs > media.durationMs)
    ) {
      this.message.textContent = "请选择起点早于终点且位于录音时长内的时间段。";
      return;
    }
    this.stop();
    let run: Playback | null = null;
    try {
      run = { context: new AudioContext(), controller: new AbortController() };
      this.run = run;
      const active = run.controller.signal;
      const request = AbortSignal.any([active, AbortSignal.timeout(15_000)]);
      this.stopButton.hidden = false;
      this.message.textContent = "正在核对权限并读取原音…";
      if (play) void run.context.resume().catch(() => {});
      const check = async (signal: AbortSignal) => {
        await this.checkSession(signal);
        await mediaBytes(this.scope, media, assessmentUploadCeiling.maxBytes, signal, true);
      };
      await this.checkSession(request);
      await checkMetadata(this.scope, this.detail.sample, media, request);
      const bytes = await mediaBytes(this.scope, media, assessmentUploadCeiling.maxBytes, request);
      const buffer = await run.context.decodeAudioData(bytes);
      request.throwIfAborted();
      if (Math.abs(buffer.duration * 1000 - media.durationMs) > 1)
        throw new SampleError("原音实际时长与登记时长不一致。");
      await check(request);
      request.throwIfAborted();
      if (this.run !== run) return;
      waveform(this.canvas, buffer, range);
      this.canvas.hidden = false;
      const playback = run;
      void watchAudioAccess(active, check, (error) => this.interrupted(playback, error));
      if (!play) {
        this.message.textContent = "原音波形已显示。";
        this.stopButton.textContent = "关闭波形";
        return;
      }
      if (run.context.state !== "running")
        throw new SampleError("设备未能开始播放，请再次点按试听。");
      const source = run.context.createBufferSource();
      source.buffer = buffer;
      source.connect(run.context.destination);
      source.onended = () => {
        if (this.run === run) this.stop("原音播放结束。");
      };
      const start = (range?.startMs ?? 0) / 1000;
      const end = Math.min((range?.endMs ?? media.durationMs) / 1000, buffer.duration);
      if (end <= start) throw new SampleError("所选时间段没有可播放的音频。");
      source.start(0, start, end - start);
      run.source = source;
      this.stopButton.textContent = "停止试听";
      this.message.textContent = range ? "正在播放所选原音片段。" : "正在播放原始录音。";
    } catch (error) {
      if (run) this.interrupted(run, error);
      else this.message.textContent = "当前浏览器无法读取录音，请稍后重试。";
    }
  }

  private interrupted(run: Playback, error: unknown): void {
    if (this.run !== run || run.controller.signal.aborted) return;
    this.stop(error instanceof SampleError ? error.message : "原音读取未完成，请重试。");
    if (error instanceof SampleError && [401, 403, 404, 410].includes(error.status))
      this.accessChanged(error);
  }
}
