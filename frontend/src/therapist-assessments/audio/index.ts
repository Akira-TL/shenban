import { AudioCapture, MAX_LOCAL_CAPTURE_MS } from "../../audio/capture.ts";
import { fitsUploadLimits, uploadDurationLimit } from "../../recording-upload/client.ts";
import { RecordingError } from "../../recording-upload/contracts.ts";
import type { AssessmentRecordingScope } from "../../recording-upload/contracts.ts";
import {
  authorizeRecording,
  recordingMessage,
  terminalRecordingError,
  watchAudioAccess,
} from "./access.ts";
import { AssessmentPlayback, assessmentMedia } from "./playback.ts";
import { AssessmentUpload } from "./upload.ts";
import "./style.css";

export interface AssessmentAudioContext {
  readonly scope: { readonly orgId: string; readonly childId: string };
  readonly assessmentId: string;
  readonly questionId: string;
  readonly signal: AbortSignal;
  readonly mutable: boolean;
  readonly recordingId: string | null;
  readonly onRecording: (recordingId: string | null) => void;
  readonly prompt?: string;
}

type Phase =
  | "idle"
  | "starting"
  | "recording"
  | "encoding"
  | "review"
  | "uploading"
  | "processing"
  | "upload-retry"
  | "processing-retry";

interface Clip {
  readonly wav: Blob;
  readonly scope: AssessmentRecordingScope;
}

function button(key: string, text: string): HTMLButtonElement {
  const element = document.createElement("button");
  element.type = "button";
  element.className = "plan-button";
  element.dataset.assessmentAudio = key;
  element.textContent = text;
  return element;
}

function activeQuestion(context: AssessmentAudioContext | null): context is AssessmentAudioContext {
  return !!context && !context.signal.aborted && !document.hidden;
}

export class AssessmentAudio {
  private readonly panel = document.createElement("section");
  private readonly record = button("record", "开始录音");
  private readonly preview = button("preview", "试听本次录音");
  private readonly confirm = button("confirm-upload", "确认上传");
  private readonly discard = button("discard", "丢弃本次录音");
  private readonly query = button("query", "查询处理结果");
  private readonly replay = button("replay", "回听录音");
  private readonly remove = button("remove", "移除作答录音");
  private readonly demo = button("demo", "播放合成示范");
  private readonly status = document.createElement("p");
  private readonly attachment = document.createElement("p");
  private readonly timer = document.createElement("p");
  private readonly capture = new AudioCapture();
  private readonly playback = new AssessmentPlayback(() => this.render());
  private context: AssessmentAudioContext | null = null;
  private events: AbortController | null = null;
  private operation: AbortController | null = null;
  private phase: Phase = "idle";
  private message = "";
  private recordingId: string | null = null;
  private attachmentChanged = false;
  private captureScope: AssessmentRecordingScope | null = null;
  private clip: Clip | null = null;
  private upload: AssessmentUpload | null = null;
  private durationMs = 0;

  constructor(container: HTMLElement) {
    this.panel.dataset.assessmentAudio = "panel";
    this.panel.setAttribute("aria-label", "题目录音与合成示范");
    this.panel.hidden = true;
    const actions = document.createElement("div");
    actions.className = "assessment-audio-actions";
    this.confirm.classList.add("plan-primary");
    actions.append(
      this.demo,
      this.record,
      this.preview,
      this.confirm,
      this.discard,
      this.query,
      this.replay,
      this.remove,
    );
    this.timer.dataset.assessmentAudio = "timer";
    this.status.dataset.assessmentAudio = "status";
    this.status.setAttribute("role", "status");
    this.status.setAttribute("aria-atomic", "true");
    this.attachment.dataset.assessmentAudio = "attachment";
    this.attachment.setAttribute("role", "status");
    this.panel.append(actions, this.timer, this.status, this.attachment);
    container.append(this.panel);

    this.record.addEventListener("click", () => {
      if (this.phase === "recording") void this.finish();
      else void this.start();
    });
    this.preview.addEventListener("click", () => this.previewClip());
    this.confirm.addEventListener("click", () => void this.submit());
    this.discard.addEventListener("click", () => this.discardClip());
    this.query.addEventListener("click", () => void this.queryResult());
    this.replay.addEventListener("click", () => this.replayRecording());
    this.remove.addEventListener("click", () => this.removeRecording());
    this.demo.addEventListener("click", () => {
      const context = this.context;
      const text = context?.prompt?.trim();
      if (activeQuestion(context) && this.canPlay && text) void this.playback.toggleDemo(text);
    });
  }

  bind(context: AssessmentAudioContext): void {
    const prior = this.context;
    if (
      !context.signal.aborted &&
      prior?.signal === context.signal &&
      prior.scope.orgId === context.scope.orgId &&
      prior.scope.childId === context.scope.childId &&
      prior.assessmentId === context.assessmentId &&
      prior.questionId === context.questionId &&
      prior.mutable === context.mutable &&
      prior.recordingId === context.recordingId &&
      prior.prompt === context.prompt
    ) {
      this.context = { ...prior, onRecording: context.onRecording };
      return;
    }
    this.clear();
    if (context.signal.aborted) return;
    this.context = { ...context, scope: { ...context.scope } };
    this.recordingId = context.recordingId;
    const events = new AbortController();
    this.events = events;
    context.signal.addEventListener("abort", () => this.clear(), { signal: events.signal });
    document.addEventListener(
      "visibilitychange",
      () => {
        if (document.hidden) this.suspendAudio();
        else this.render();
      },
      events,
    );
    for (const event of ["pagehide", "popstate"]) {
      window.addEventListener(event, () => this.clear(), events);
    }
    window.addEventListener("offline", () => this.suspendAudio(), events);
    window.addEventListener(
      "blur",
      () => {
        if (this.phase === "recording" || this.playback.kind) this.suspendAudio();
      },
      events,
    );
    this.render();
  }

  clear(): void {
    this.events?.abort();
    this.events = null;
    this.context = null;
    this.recordingId = null;
    this.attachmentChanged = false;
    this.message = "";
    this.resetWork();
  }

  private get canPlay(): boolean {
    return this.phase === "idle" || this.phase === "review" || this.phase === "upload-retry";
  }

  private current(request: AbortController): boolean {
    return this.operation === request && !request.signal.aborted && activeQuestion(this.context);
  }

  private endOperation(): void {
    this.operation?.abort();
    this.operation = null;
  }

  private resetWork(): void {
    this.endOperation();
    this.capture.cancel();
    this.captureScope = null;
    this.clip = null;
    this.upload?.discard();
    this.upload = null;
    this.durationMs = 0;
    this.phase = "idle";
    this.playback.stop();
  }

  private suspendAudio(): void {
    if (this.phase !== "idle" || this.playback.kind) {
      this.message = "音频操作已中断。仍可填写文字观察。";
      this.resetWork();
    } else this.render();
  }

  private show(phase: Phase, message: string): void {
    this.phase = phase;
    this.message = message;
    this.render();
  }

  private authorize(
    context: AssessmentAudioContext,
    signal: AbortSignal,
    original?: AssessmentRecordingScope,
  ) {
    const { assessmentId, questionId, scope } = context;
    return authorizeRecording(
      { orgId: scope.orgId, assessmentId, questionId },
      scope.childId,
      signal,
      original,
    );
  }

  private async start(): Promise<void> {
    const context = this.context;
    if (!activeQuestion(context) || !context.mutable || this.phase !== "idle") return;
    this.resetWork();
    const request = new AbortController();
    this.operation = request;
    this.show("starting", "正在核对录音许可…");
    try {
      this.capture.prepare();
      const scope = await this.authorize(context, request.signal);
      if (!this.current(request)) return;
      this.captureScope = scope;
      void watchAudioAccess(
        request.signal,
        (signal) => this.authorize(context, signal, scope),
        (error) => {
          if (this.current(request)) {
            this.rejectRecording(recordingMessage(error, "录音许可无法核对，采音已停止。"));
          }
        },
      );
      this.show("starting", "请允许使用麦克风以开始录音。");
      const started = await this.capture.start({
        maximumMs: Math.min(uploadDurationLimit(scope.context), MAX_LOCAL_CAPTURE_MS),
        frame: ({ durationMs }) => {
          if (!this.current(request)) return;
          this.durationMs = durationMs;
          this.renderTimer();
        },
        interrupted: (message) => {
          if (this.current(request)) this.rejectRecording(message);
        },
        limit: () => {
          if (this.current(request)) void this.finish();
        },
      });
      if (started && this.current(request)) this.show("recording", "录音中");
    } catch (error) {
      if (this.current(request)) {
        this.rejectRecording(
          recordingMessage(
            error,
            error instanceof Error && this.captureScope
              ? error.message
              : "暂时无法核对录音许可或启动麦克风。",
          ),
        );
      }
    }
  }

  private async finish(): Promise<void> {
    const request = this.operation;
    const scope = this.captureScope;
    if (!request || !scope || !this.current(request) || this.phase !== "recording") return;
    this.show("encoding", "正在整理本次录音…");
    try {
      const wav = await this.capture.finish();
      if (!this.current(request)) return;
      if (!fitsUploadLimits(wav, scope.context)) {
        throw new RecordingError("本次录音未达到服务要求的时长或大小，请重新录音。");
      }
      this.endOperation();
      this.captureScope = null;
      this.clip = { wav, scope };
      this.show("review", "本次录音仅保留在本页。确认上传后才会提交给服务器。");
    } catch (error) {
      if (this.current(request)) {
        this.rejectRecording(recordingMessage(error, "未能整理本次录音，请重新录音。"));
      }
    }
  }

  private rejectRecording(message: string): void {
    this.message = `${message} 仍可填写文字观察。`;
    this.resetWork();
  }

  private discardClip(): void {
    if (!activeQuestion(this.context) || this.phase === "idle") return;
    this.message = this.upload?.completionRequested
      ? "已停止本页操作。服务器收到的处理请求仍以其实际结果为准。"
      : "已丢弃本次录音。";
    this.resetWork();
  }

  private async submit(): Promise<void> {
    const context = this.context;
    const clip = this.clip;
    if (!activeQuestion(context) || !context.mutable || !clip) return;
    if (this.phase !== "review" && this.phase !== "upload-retry") return;
    this.playback.stop();
    const request = new AbortController();
    this.operation = request;
    this.show("uploading", "正在重新核对录音许可…");
    try {
      const scope = await this.authorize(context, request.signal, clip.scope);
      if (!this.current(request)) return;
      this.upload ??= new AssessmentUpload(scope);
      await this.upload.send(scope, clip.wav, request.signal, (message) => {
        if (this.current(request)) this.show("uploading", message);
      });
      if (!this.current(request)) return;
      this.clip = null;
    } catch (error) {
      if (!this.current(request)) return;
      this.endOperation();
      const message = recordingMessage(error, "上传或处理回执暂时无法核对。");
      if (terminalRecordingError(error)) this.rejectRecording(message);
      else this.show("upload-retry", `${message} 可重试本次提交。`);
      return;
    }
    await this.queryResult();
  }

  private async queryResult(): Promise<void> {
    const context = this.context;
    const upload = this.upload;
    if (!activeQuestion(context) || !context.mutable || !upload || this.clip) return;
    if (this.phase !== "uploading" && this.phase !== "processing-retry") return;
    this.endOperation();
    const request = new AbortController();
    this.operation = request;
    this.show("processing", "正在查询录音处理结果…");
    let id: string | null;
    try {
      id = await upload.result(request.signal, (message) => {
        if (this.current(request)) this.show("processing", message);
      });
    } catch (error) {
      if (!this.current(request)) return;
      this.endOperation();
      const message = recordingMessage(error, "处理结果尚未核实。");
      if (terminalRecordingError(error)) this.rejectRecording(message);
      else this.show("processing-retry", `${message} 可再次查询原任务。`);
      return;
    }
    if (!this.current(request)) return;
    this.endOperation();
    if (!id) {
      this.show("processing-retry", "录音处理尚无结果，可稍后查询原任务。");
      return;
    }
    this.recordingId = id;
    this.attachmentChanged = true;
    this.message = "";
    this.resetWork();
    this.context?.onRecording(id);
  }

  private previewClip(): void {
    const context = this.context;
    const clip = this.clip;
    if (!activeQuestion(context) || !this.canPlay || !clip) return;
    const check = async (signal: AbortSignal) => {
      try {
        await this.authorize(context, signal, clip.scope);
      } catch (error) {
        if (!signal.aborted && this.clip === clip && terminalRecordingError(error)) {
          this.rejectRecording(recordingMessage(error, "本次录音许可已不可用。"));
        }
        throw error;
      }
    };
    void this.playback.toggle(
      "preview",
      async (signal) => {
        await check(signal);
        return clip.wav;
      },
      check,
    );
  }

  private replayRecording(): void {
    const context = this.context;
    if (!activeQuestion(context) || !this.canPlay || !this.recordingId) return;
    const { load, check } = assessmentMedia(context.scope.orgId, this.recordingId);
    void this.playback.toggle("replay", load, check);
  }

  private removeRecording(): void {
    const context = this.context;
    if (!activeQuestion(context) || !context.mutable || this.phase !== "idle" || !this.recordingId)
      return;
    this.recordingId = null;
    this.attachmentChanged = true;
    this.message = "";
    this.playback.stop();
    context.onRecording(null);
  }

  private renderTimer(): void {
    const scope = this.captureScope ?? this.clip?.scope;
    const seconds = Math.floor(this.durationMs / 100) / 10;
    const text =
      scope && this.phase !== "starting"
        ? `${seconds.toFixed(1)} 秒 / 最长 ${Math.floor(uploadDurationLimit(scope.context)) / 1000} 秒`
        : "";
    if (this.timer.textContent !== text) this.timer.textContent = text;
  }

  private render(): void {
    const context = this.context;
    this.panel.hidden = !context || context.signal.aborted;
    this.panel.dataset.phase = this.phase;
    const usable = activeQuestion(context);
    const editable = usable && context.mutable;
    const idle = this.phase === "idle";
    const recording = this.phase === "recording";
    const draft = this.phase === "review" || this.phase === "upload-retry";
    const playing = this.playback.kind;
    const needsGesture = this.playback.needsGesture;
    this.record.hidden = !context?.mutable || (!idle && !recording);
    this.record.disabled = !editable;
    this.record.textContent = recording ? "停止录音" : this.recordingId ? "重新录音" : "开始录音";
    this.preview.hidden = !draft || !this.clip;
    this.preview.disabled = !usable;
    this.preview.textContent = playing === "preview" && !needsGesture ? "停止试听" : "试听本次录音";
    this.confirm.hidden = this.preview.hidden;
    this.confirm.disabled = !editable;
    this.confirm.textContent = this.phase === "upload-retry" ? "重试上传" : "确认上传";
    this.discard.hidden = !editable || idle;
    this.discard.textContent = this.upload?.completionRequested ? "停止本页操作" : "丢弃本次录音";
    this.query.hidden = !editable || this.phase !== "processing-retry";
    this.replay.hidden = !this.recordingId;
    this.replay.disabled = !usable || !this.canPlay;
    this.replay.textContent = playing === "replay" && !needsGesture ? "停止回听" : "回听录音";
    this.remove.hidden = !context?.mutable || !this.recordingId;
    this.remove.disabled = !editable || !idle;
    this.demo.hidden = !context?.prompt?.trim();
    this.demo.disabled = !usable || !this.canPlay;
    this.demo.textContent = playing === "demo" ? "停止合成示范" : "播放合成示范";
    this.renderTimer();
    this.status.textContent = this.playback.message || this.message;
    const attachment = this.attachmentChanged
      ? this.recordingId
        ? "录音已处理。请提交作答以保存关联。"
        : "请提交作答以保存录音关联的移除。"
      : "";
    if (this.attachment.textContent !== attachment) this.attachment.textContent = attachment;
  }
}
