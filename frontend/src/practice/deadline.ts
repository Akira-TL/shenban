import { AudioCapture, type CaptureOptions } from "../audio/capture.ts";
import { MAX_RECORDING_MS } from "../audio/wav.ts";
import { accessClock, type AccessClock } from "../child-context/offline-access.ts";

export const trainingLimitMessage = "已到监护人设置的训练时限。可以查看训练总结或返回训练中心。";

export class PracticeDeadline {
  private readonly ends: AccessClock | null;
  private expired = false;

  constructor(deadlineAt: string, serverTime: string | null, observedAt: number) {
    const duration = serverTime ? Date.parse(deadlineAt) - Date.parse(serverTime) : NaN;
    const now = accessClock();
    const monotonic = observedAt + duration;
    this.ends = Number.isFinite(monotonic)
      ? { wall: now.wall + (monotonic - now.monotonic), monotonic }
      : null;
  }

  get notice(): string {
    return this.ends
      ? trainingLimitMessage
      : "暂时无法核对训练时限。可以查看训练总结或返回训练中心。";
  }

  private get remainingMs(): number {
    if (!this.ends || this.expired) return 0;
    const now = accessClock();
    const remaining = Math.min(this.ends.wall - now.wall, this.ends.monotonic - now.monotonic);
    if (remaining <= 0) this.expired = true;
    return remaining;
  }

  get reached(): boolean {
    return this.remainingMs <= 0;
  }

  watch(page: AbortSignal, exercise: HTMLElement, expire: () => void): () => void {
    const controller = new AbortController();
    const signal = AbortSignal.any([controller.signal, page]);
    let timer: ReturnType<typeof setTimeout> | undefined;
    const stop = () => {
      clearTimeout(timer);
      controller.abort();
    };
    const check = () => {
      clearTimeout(timer);
      if (signal.aborted) return;
      const remaining = this.remainingMs;
      if (remaining > 0) {
        timer = setTimeout(check, Math.min(Math.ceil(remaining), 2_147_483_647));
        return;
      }
      stop();
      expire();
    };
    signal.addEventListener("abort", () => clearTimeout(timer), { once: true });
    document.addEventListener("visibilitychange", check, { signal });
    window.addEventListener("pageshow", check, { signal });
    window.addEventListener("focus", check, { signal });
    exercise.addEventListener("click", check, { capture: true, signal });
    check();
    return stop;
  }

  capture(
    expire: () => void,
    microphone = new AudioCapture(),
  ): Pick<AudioCapture, "prepare" | "start" | "finish" | "cancel"> {
    return {
      prepare: () => {
        if (!this.reached) microphone.prepare();
      },
      start: async (options: CaptureOptions = {}) => {
        const remaining = this.remainingMs;
        if (remaining <= 0) {
          microphone.cancel();
          expire();
          return false;
        }
        const started = await microphone.start({
          ...options,
          maximumMs: Math.min(options.maximumMs ?? MAX_RECORDING_MS, remaining),
          frame: (frame) => {
            if (this.reached) {
              microphone.cancel();
              expire();
            } else options.frame?.(frame);
          },
        });
        if (!this.reached) return started;
        microphone.cancel();
        expire();
        return false;
      },
      finish: () => microphone.finish(),
      cancel: () => microphone.cancel(),
    };
  }
}
