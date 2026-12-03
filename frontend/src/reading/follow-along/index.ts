import { AudioCapture } from "../../audio/capture.ts";
import { isUuid } from "../../grants/api/primitives.ts";
import { attemptLabels } from "../../practice/api/sessions.ts";
import type {
  ActiveInterval,
  AttemptBinding,
  AttemptInput,
  TrainingAttempt,
  TrainingSession,
} from "../../practice/api/sessions.ts";
import { accessDenied, PracticeError, practiceError } from "../../practice/api/transport.ts";
import type { ChildBinding } from "../../practice/api/transport.ts";
import { PracticeClock } from "../../practice/clock.ts";
import { PracticeDeadline } from "../../practice/deadline.ts";
import { RecordingFlow } from "../../recording-upload/flow.ts";
import type { BookDetail } from "../api/types.ts";
import { FollowAlongPractice, saveFollowAlong } from "./practice.ts";
import { FollowAlongView, recordingControls } from "./view.ts";
import type { FollowAlongAction } from "./view.ts";

export interface FollowAlongOptions {
  readonly child: ChildBinding;
  readonly book: Pick<BookDetail, "versionId" | "dataOrigin" | "pages">;
  readonly signal: AbortSignal;
  readonly stopPageAudio: () => void;
  readonly onPlaybackBlockChange?: () => void;
  readonly onAccessLost?: (error: unknown) => void;
}

export interface FollowAlongPanel {
  readonly blocksPlayback: boolean;
  readonly hasUnsavedRecording: boolean;
  show(pageId: string | null): HTMLElement | null;
  dispose(): void;
}

interface Clip {
  readonly binding: AttemptBinding;
  readonly training: TrainingSession;
  readonly flow: RecordingFlow;
  readonly clock: PracticeClock;
  intervals: readonly ActiveInterval[] | null;
  approved: boolean;
  abandoning: boolean;
}

interface PageState {
  readonly itemId: string;
  capture: AudioCapture | null;
  clip: Clip | null;
  pending: AttemptInput | null;
  receipt: TrainingAttempt | null;
  request: AbortController | null;
  verified: boolean;
  message: string;
}

const micPhases = ["checking", "ready", "starting", "recording", "encoding"];
const startPhases = ["closed", "unavailable", "failed", "cancelled", "interrupted"];
const limitMessage = "已到监护人设置的跟读时限，可以继续阅读本页。";

class BookFollowAlong implements FollowAlongPanel {
  private readonly lifetime = new AbortController();
  private readonly child: ChildBinding;
  private readonly practice: FollowAlongPractice;
  private readonly view = new FollowAlongView((action) => this.perform(action));
  private readonly pageIds: ReadonlySet<string>;
  private readonly pages = new Map<string, PageState>();
  private page: PageState | null = null;
  private expiry: ReturnType<typeof setTimeout> | undefined;
  private stopLimitWatch: (() => void) | undefined;
  private limit: PracticeDeadline | null = null;
  private accessMessage = "";
  private playbackBlocked = false;

  constructor(private readonly options: FollowAlongOptions) {
    const { book, child, signal } = options;
    this.child = { childId: child.childId, sessionId: child.sessionId };
    this.practice = new FollowAlongPractice(this.child, book.versionId, book.dataOrigin);
    this.pageIds = new Set(book.pages.map(({ pageId }) => pageId.toLowerCase()));
    if (signal.aborted) {
      this.dispose();
      return;
    }
    const events = { signal: this.lifetime.signal };
    signal.addEventListener("abort", () => this.dispose(), { ...events, once: true });
    window.addEventListener("pagehide", () => this.dispose(), events);
    window.addEventListener("offline", () => this.pause(), events);
    window.addEventListener("online", () => this.resume(), events);
    document.addEventListener(
      "visibilitychange",
      () => {
        if (document.hidden) this.pause();
        else this.resume();
      },
      events,
    );
  }

  get blocksPlayback(): boolean {
    const page = this.page;
    const flow = page?.clip?.flow;
    return Boolean(
      page && this.live(page) && (page.capture || (flow && micPhases.includes(flow.phase))),
    );
  }

  get hasUnsavedRecording(): boolean {
    return Array.from(this.pages.values()).some(({ capture, pending, clip }) =>
      Boolean(
        capture ||
        pending ||
        clip?.flow.needsConfirmation ||
        (clip?.flow.phase === "succeeded" && !clip.abandoning),
      ),
    );
  }

  show(pageId: string | null): HTMLElement | null {
    if (this.lifetime.signal.aborted) return null;
    const key =
      isUuid(pageId) && this.pageIds.has(pageId.toLowerCase()) ? pageId.toLowerCase() : null;
    if (this.page?.itemId === key) return this.view.element;
    const previous = this.page;
    this.page = null;
    if (previous) this.deactivate(previous);
    if (key) {
      this.page = this.pages.get(key) ?? {
        itemId: key,
        capture: null,
        clip: null,
        pending: null,
        receipt: null,
        request: null,
        verified: false,
        message: "",
      };
      this.pages.set(key, this.page);
    }
    this.resume();
    return this.page ? this.view.element : null;
  }

  dispose(): void {
    if (this.lifetime.signal.aborted) return;
    this.lifetime.abort();
    this.page = null;
    this.clear();
    this.view.element.remove();
    this.render();
  }

  private clear(): void {
    clearTimeout(this.expiry);
    this.stopLimitWatch?.();
    this.stopLimitWatch = undefined;
    this.limit = null;
    for (const page of this.pages.values()) {
      this.deactivate(page);
      this.dropClip(page);
      page.pending = null;
      page.receipt = null;
    }
    this.pages.clear();
    this.practice.clear();
  }

  private live(page: PageState): boolean {
    return (
      this.page === page &&
      !this.lifetime.signal.aborted &&
      !this.accessMessage &&
      !document.hidden &&
      navigator.onLine
    );
  }

  private dropClip(page: PageState): void {
    const clip = page.clip;
    page.clip = null;
    clip?.clock.setActive(false);
    clip?.flow.suspend();
  }

  private deactivate(page: PageState): void {
    page.request?.abort();
    page.request = null;
    page.verified = false;
    if (page.capture || (page.clip && !page.clip.approved && page.clip.flow.needsConfirmation))
      page.message = "已放弃未上传的录音。";
    page.capture?.cancel();
    page.capture = null;
    if (!page.clip?.approved) this.dropClip(page);
  }

  private pause(): void {
    if (this.page) this.deactivate(this.page);
    this.render();
  }

  private needsVerification(page: PageState): boolean {
    return !page.verified && Boolean(page.clip?.approved || page.pending || page.receipt);
  }

  private resume(): void {
    const page = this.page;
    if (page && this.live(page) && this.needsVerification(page)) void this.verify(page);
    else this.render();
  }

  private loseAccess(error: unknown): void {
    if (this.accessMessage || this.lifetime.signal.aborted) return;
    this.accessMessage = practiceError(error);
    this.clear();
    this.render();
    this.options.onAccessLost?.(error);
  }

  private async authorize(signal: AbortSignal) {
    const child = await this.practice.authorize(signal);
    signal.throwIfAborted();
    clearTimeout(this.expiry);
    const remaining = Date.parse(child.meta.sessionExpiresAt) - Date.parse(child.meta.serverTime);
    this.expiry = setTimeout(
      () => {
        this.loseAccess(new PracticeError("儿童模式已到期，请家长重新开启。", 401));
      },
      Math.min(remaining, 2_147_483_647),
    );
    return child;
  }

  private stopAtLimit(): void {
    const page = this.page;
    if (page && !page.clip?.approved && !page.pending) {
      this.deactivate(page);
      page.message = limitMessage;
    }
    this.render();
  }

  private applyLimit(
    training: TrainingSession,
    serverTime: string | null,
    requestedAt: number,
  ): void {
    this.stopLimitWatch?.();
    this.stopLimitWatch = undefined;
    const limit = training.practiceDeadlineAt
      ? new PracticeDeadline(training.practiceDeadlineAt, serverTime, requestedAt)
      : null;
    this.limit = limit;
    if (!limit) return;
    if (limit.reached)
      throw new PracticeError(serverTime ? limitMessage : "暂时无法核对本次跟读时限。", 409);
    this.stopLimitWatch = limit.watch(this.lifetime.signal, this.view.element, () =>
      this.stopAtLimit(),
    );
  }

  private async run(page: PageState, work: (signal: AbortSignal) => Promise<void>): Promise<void> {
    if (!this.live(page) || page.request) return;
    const request = new AbortController();
    page.request = request;
    page.message = "";
    this.render();
    try {
      await work(request.signal);
    } catch (error: unknown) {
      if (!this.live(page) || request.signal.aborted || page.request !== request) return;
      if (accessDenied(error)) this.loseAccess(error);
      else page.message = practiceError(error);
    } finally {
      if (page.request === request) {
        page.request = null;
        this.render();
      }
    }
  }

  private verify(page: PageState): Promise<void> {
    return this.run(page, async (signal) => {
      await this.authorize(signal);
      signal.throwIfAborted();
      if (this.live(page)) page.verified = true;
    });
  }

  private async start(page: PageState): Promise<void> {
    if (
      page.capture ||
      page.request ||
      page.pending ||
      (page.clip && !startPhases.includes(page.clip.flow.phase))
    )
      return;
    if (
      !navigator.mediaDevices?.getUserMedia ||
      typeof AudioContext === "undefined" ||
      typeof crypto.randomUUID !== "function"
    ) {
      page.message = "当前浏览器无法采音。可继续阅读、朗读或记下跟读笔记。";
      this.dropClip(page);
      this.render();
      return;
    }
    this.dropClip(page);
    const capture = new AudioCapture();
    page.capture = capture;
    this.options.stopPageAudio();
    if (!this.live(page) || page.capture !== capture) return;
    try {
      capture.prepare();
    } catch {
      capture.cancel();
    }
    await this.run(page, async (signal) => {
      const { meta } = await this.authorize(signal);
      if (!this.live(page) || page.capture !== capture) return;
      page.verified = true;
      const requestedAt = performance.now();
      const { data, serverTime, observedAt } = await this.practice.open(meta.csrfToken, signal);
      signal.throwIfAborted();
      if (!this.live(page) || page.capture !== capture) return;
      this.applyLimit(data, serverTime, requestedAt);
      if (signal.aborted || page.capture !== capture) return;
      const limit = this.limit;
      const microphone =
        limit?.capture(() => {
          if (this.limit === limit) this.stopAtLimit();
        }, capture) ?? capture;
      const binding: AttemptBinding = {
        trainingSessionId: data.trainingSessionId,
        itemId: page.itemId,
        attemptId: crypto.randomUUID(),
      };
      const flow: RecordingFlow = new RecordingFlow(
        () => (this.accessMessage || this.lifetime.signal.aborted ? null : this.child.childId),
        () => this.captureChanged(page, flow),
        {
          prepare: () => microphone.prepare(),
          start: (options) => microphone.start(options),
          finish: () => microphone.finish(),
          cancel: () => {
            if (page.capture !== capture) capture.cancel();
          },
        },
        { purpose: "service", sessionId: this.child.sessionId, practice: binding },
      );
      page.clip = {
        training: data,
        binding,
        flow,
        clock: new PracticeClock(data.startedAt, serverTime, observedAt),
        intervals: null,
        approved: false,
        abandoning: false,
      };
      const opening = flow.open();
      if (page.capture === capture) page.capture = null;
      await opening;
      if (!this.live(page) || signal.aborted || page.clip?.flow !== flow) return;
      if (flow.phase === "ready") await flow.start();
      if (flow.phase === "unavailable" && this.live(page) && !signal.aborted)
        await this.authorize(signal);
    });
    if (page.capture === capture) {
      page.capture = null;
      capture.cancel();
      this.render();
    }
  }

  private captureChanged(page: PageState, flow: RecordingFlow): void {
    const clip = page.clip;
    if (!clip || clip.flow !== flow || !this.live(page)) return;
    clip.clock.setActive(flow.phase === "recording");
    if (flow.phase === "review") clip.intervals ??= clip.clock.take();
    if (flow.phase === "unavailable" && !page.request) void this.verify(page);
    else this.render();
  }

  private async save(page: PageState, clip: Clip): Promise<void> {
    if (page.request || clip.abandoning) return;
    const job = clip.flow.job;
    const recover = page.pending !== null;
    if (!page.pending) {
      if (
        !clip.approved ||
        job?.status !== "succeeded" ||
        !isUuid(job.resultRef) ||
        !clip.intervals
      )
        return;
      page.pending = {
        attemptId: clip.binding.attemptId,
        itemId: clip.binding.itemId,
        recordingId: job.resultRef,
        action: "record",
        activeIntervals: clip.intervals,
      };
    }
    const body = page.pending;
    await this.run(page, async (signal) => {
      const { meta } = await this.authorize(signal);
      const receipt = await saveFollowAlong(clip.training, body, meta.csrfToken, recover, signal);
      await this.authorize(signal);
      signal.throwIfAborted();
      if (this.live(page) && page.pending === body) {
        page.pending = null;
        page.receipt = receipt;
        this.dropClip(page);
      }
    });
  }

  private cancel(page: PageState): void {
    const clip = page.clip;
    if (page.pending && page.request) return;
    if (page.pending) {
      page.pending = null;
      this.dropClip(page);
      page.message = "已停止重试。此次提交可能已经送达服务端。";
    } else if (clip?.approved && clip.flow.needsConfirmation) {
      clip.abandoning = true;
      void clip.flow.cancel();
      return;
    } else {
      const processed = clip?.flow.phase === "succeeded";
      this.deactivate(page);
      this.dropClip(page);
      page.verified = true;
      page.message = processed ? "本页跟读尚未保存。录音已由服务端处理。" : "已取消本段录音。";
    }
    this.render();
  }

  private perform(action: FollowAlongAction): void {
    const page = this.page;
    if (!page || !this.live(page)) return;
    if (action === "verify") {
      void this.verify(page);
      return;
    }
    if (this.needsVerification(page)) return;
    const clip = page.clip;
    switch (action) {
      case "start":
        void this.start(page);
        break;
      case "cancel":
        this.cancel(page);
        break;
      case "abandon":
        if (clip?.flow.phase === "cancel-error") {
          this.dropClip(page);
          page.message = "本页跟读尚未保存。服务端取消结果未确认。";
          this.render();
        }
        break;
      case "finish":
        if (clip?.flow.phase === "recording") void clip.flow.finish();
        break;
      case "upload":
        if (
          clip &&
          !clip.abandoning &&
          clip.intervals &&
          clip.flow.fitsUpload &&
          (clip.flow.phase === "review" || clip.flow.phase === "upload-error")
        ) {
          clip.approved = true;
          page.message = "";
          void clip.flow.submit();
        }
        break;
      case "query":
        if (clip?.flow.phase === "job-error") void clip.flow.queryJob();
        break;
      case "save":
        if (clip) void this.save(page, clip);
        break;
    }
  }

  private render(): void {
    const page = this.page;
    if (!page) this.view.show({ message: "" });
    else if (this.accessMessage) this.view.show({ message: this.accessMessage });
    else if (!navigator.onLine || document.hidden) {
      this.view.show({
        message: navigator.onLine ? "本页已停止采音。" : "当前离线，请联网后继续跟读。",
      });
    } else if (this.needsVerification(page)) {
      this.view.show({
        message: page.message || "正在核对儿童模式…",
        primary: page.request ? undefined : ["verify", "核对儿童模式"],
      });
    } else if (page.capture) {
      this.view.show({ message: "正在打开本页练习…", secondary: ["cancel", "取消录音"] });
    } else if (page.pending) {
      this.view.show({
        message: page.request ? "正在核对并保存本页跟读…" : page.message || "保存结果待核对。",
        primary: page.request ? undefined : ["save", "核对并重试保存"],
        secondary: page.request ? undefined : ["cancel", "停止重试"],
      });
    } else if (page.clip) {
      const state = recordingControls(page.clip.flow, page.clip.abandoning);
      this.view.show({ ...state, message: page.message || state.message });
    } else {
      const receipt = page.receipt;
      const reached = this.limit?.reached === true;
      this.view.show({
        message:
          page.message ||
          (reached ? limitMessage : receipt ? `本页跟读${attemptLabels[receipt.status]}。` : ""),
        primary: ["start", reached ? "重新核对跟读时限" : receipt ? "再录一遍" : "开始跟读录音"],
      });
    }
    const blocked = this.blocksPlayback;
    if (blocked !== this.playbackBlocked) {
      this.playbackBlocked = blocked;
      queueMicrotask(() => {
        if (!this.lifetime.signal.aborted && this.playbackBlocked === blocked)
          this.options.onPlaybackBlockChange?.();
      });
    }
  }
}

export function mountFollowAlong(options: FollowAlongOptions): FollowAlongPanel {
  return new BookFollowAlong(options);
}
