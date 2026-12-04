import { MAX_RECORDING_MS, recordedWave } from "./wav.ts";

export const MAX_LOCAL_CAPTURE_MS = 60_000;

export interface CaptureFrame {
  readonly durationMs: number;
  readonly amplitude: number;
}

export interface CaptureOptions {
  readonly maximumMs?: number;
  readonly preserveLevels?: boolean;
  readonly frame?: (value: CaptureFrame) => void;
  readonly interrupted?: (message: string) => void;
  readonly limit?: () => void;
}

interface Input {
  readonly context: AudioContext;
  readonly events: AbortController;
  readonly samples: Float32Array[];
  readonly options: CaptureOptions;
  readonly maximum: number;
  stream: MediaStream | null;
  source: MediaStreamAudioSourceNode | null;
  processor: AudioWorkletNode | ScriptProcessorNode | null;
  timer?: ReturnType<typeof setInterval>;
  frames: number;
  lastFrame: number;
  reported: number;
  peak: number;
  started: boolean;
}

function release(input: Input): void {
  if (input.events.signal.aborted) return;
  input.events.abort();
  clearInterval(input.timer);
  input.source?.disconnect();
  input.processor?.disconnect();
  if (input.processor && "port" in input.processor) input.processor.port.close();
  input.stream?.getTracks().forEach((track) => track.stop());
  if (input.context.state !== "closed") void input.context.close().catch(() => {});
}

export class AudioCapture {
  private input: Input | null = null;
  private encoding: AbortController | null = null;
  private prepared: { context: AudioContext; resumed: Promise<void> } | null = null;

  prepare(): void {
    if (this.prepared || this.input || typeof AudioContext === "undefined") return;
    const context = new AudioContext();
    const resumed = context.resume();
    void resumed.catch(() => {});
    this.prepared = { context, resumed };
  }

  get running(): boolean {
    return this.input?.started === true;
  }

  private interrupt(input: Input, message: string): void {
    if (this.input !== input || input.events.signal.aborted) return;
    this.cancel();
    input.options.interrupted?.(message);
  }

  private receive(input: Input, samples: Float32Array): void {
    if (input !== this.input || !input.started || input.events.signal.aborted || !samples.length)
      return;
    const size = Math.min(samples.length, input.maximum - input.frames);
    const block = size === samples.length ? samples : samples.slice(0, size);
    input.samples.push(block);
    input.frames += size;
    input.lastFrame = performance.now();
    let energy = 0;
    for (const value of block) energy += value * value;
    input.peak = Math.max(input.peak, Math.sqrt(energy / size));
    const rate = input.context.sampleRate;
    if (
      !input.reported ||
      input.frames - input.reported >= rate / 30 ||
      input.frames === input.maximum
    ) {
      input.options.frame?.({
        durationMs: (input.frames * 1000) / rate,
        amplitude: Math.min(1, input.peak),
      });
      input.reported = input.frames;
      input.peak = 0;
    }
    if (input.frames === input.maximum && this.input === input) {
      release(input);
      input.options.limit?.();
    }
  }

  private async connect(input: Input, stream: MediaStream): Promise<void> {
    const { context, events } = input;
    const source = context.createMediaStreamSource(stream);
    input.source = source;
    if (context.audioWorklet && typeof AudioWorkletNode !== "undefined") {
      const { default: moduleUrl } =
        await import("../recording-upload/sampling.worklet.ts?worker&url");
      if (events.signal.aborted) return;
      await context.audioWorklet.addModule(moduleUrl);
      if (events.signal.aborted) return;
      const node = new AudioWorkletNode(context, "shenban-recording-input", {
        channelCount: 1,
        channelCountMode: "explicit",
        outputChannelCount: [1],
      });
      input.processor = node;
      node.port.onmessage = (event: MessageEvent<unknown>) => {
        if (event.data instanceof ArrayBuffer) this.receive(input, new Float32Array(event.data));
      };
      node.addEventListener(
        "processorerror",
        () => this.interrupt(input, "音频采样中断，请重新录音。"),
        events,
      );
    } else {
      const node = context.createScriptProcessor(1024, 1, 1);
      input.processor = node;
      node.addEventListener(
        "audioprocess",
        (event) => {
          event.outputBuffer.getChannelData(0).fill(0);
          if (event.inputBuffer.numberOfChannels)
            this.receive(input, event.inputBuffer.getChannelData(0).slice());
        },
        events,
      );
    }
    source.connect(input.processor);
    input.processor.connect(context.destination);
  }

  async start(options: CaptureOptions = {}): Promise<boolean> {
    if (!navigator.mediaDevices?.getUserMedia || typeof AudioContext === "undefined")
      throw new Error("当前浏览器无法打开麦克风，可以打字或使用快捷短语。");
    const maximumMs = options.maximumMs ?? MAX_RECORDING_MS;
    if (!Number.isFinite(maximumMs) || maximumMs <= 0 || maximumMs > MAX_LOCAL_CAPTURE_MS)
      throw new Error("录音时长配置无效。");
    const prepared = this.prepared;
    this.prepared = null;
    this.cancel();
    const context = prepared?.context ?? new AudioContext();
    const input: Input = {
      context,
      events: new AbortController(),
      options,
      samples: [],
      maximum: Math.max(1, Math.floor((context.sampleRate * maximumMs) / 1000)),
      stream: null,
      source: null,
      processor: null,
      frames: 0,
      lastFrame: 0,
      reported: 0,
      peak: 0,
      started: false,
    };
    this.input = input;
    input.timer = setTimeout(
      () => this.interrupt(input, "麦克风等待超时，请点按重试或改用打字。"),
      15000,
    );
    try {
      const audio: boolean | MediaTrackConstraints = options.preserveLevels
        ? {
            autoGainControl: { exact: false },
            noiseSuppression: { exact: false },
            echoCancellation: { exact: false },
          }
        : true;
      const acquire = navigator.mediaDevices
        .getUserMedia({ audio, video: false })
        .then((stream) => {
          if (this.input !== input) {
            stream.getTracks().forEach((track) => track.stop());
            return;
          }
          input.stream = stream;
          const track = stream.getAudioTracks()[0];
          if (!track || track.readyState === "ended") throw new Error("没有可用的麦克风音轨。");
          for (const name of ["ended", "mute"])
            track.addEventListener(
              name,
              () => this.interrupt(input, "麦克风已中断，本段录音已丢弃。"),
              input.events,
            );
        });
      await Promise.all([acquire, prepared?.resumed ?? context.resume()]);
      if (this.input !== input || !input.stream) return false;
      await this.connect(input, input.stream);
      if (this.input !== input) return false;
      if (context.state !== "running") throw new Error("麦克风尚未开始采样，请点按重试。");
      context.addEventListener(
        "statechange",
        () => {
          if (context.state !== "running") this.interrupt(input, "音频输入已中断，请重新录音。");
        },
        input.events,
      );
      input.started = true;
      input.lastFrame = performance.now();
      clearTimeout(input.timer);
      input.timer = setInterval(() => {
        if (performance.now() - input.lastFrame >= 5000)
          this.interrupt(input, "麦克风连续5秒没有返回音频帧，请检查设备后重试。");
      }, 1000);
      return true;
    } catch (error: unknown) {
      if (this.input !== input) return false;
      this.cancel();
      if (
        error instanceof DOMException &&
        ["NotAllowedError", "SecurityError"].includes(error.name)
      )
        throw new Error("没有获得麦克风权限，可以打字或使用快捷短语。");
      if (error instanceof DOMException && error.name === "NotFoundError")
        throw new Error("没有找到麦克风。");
      throw new Error("麦克风未能开始采样，请检查输入设备，也可以打字或使用快捷短语。");
    }
  }

  async finish(): Promise<Blob> {
    const input = this.input;
    if (!input) throw new Error("没有可提交的录音。");
    this.input = null;
    const encoding = new AbortController();
    this.encoding = encoding;
    release(input);
    try {
      const encoded = recordedWave(
        input.samples,
        input.frames,
        input.context.sampleRate,
        encoding.signal,
      );
      input.samples.length = 0;
      const wav = await encoded;
      encoding.signal.throwIfAborted();
      return wav;
    } finally {
      if (this.encoding === encoding) this.encoding = null;
    }
  }

  cancel(): void {
    this.encoding?.abort(new Error("本次录音已取消。"));
    this.encoding = null;
    if (this.prepared) {
      void this.prepared.context.close().catch(() => {});
      this.prepared = null;
    }
    const input = this.input;
    this.input = null;
    if (input) {
      release(input);
      input.samples.length = 0;
    }
  }
}
