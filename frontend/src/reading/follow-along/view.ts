import { action, el, notice } from "../ui/dom.ts";
import type { RecordingFlow } from "../../recording-upload/flow.ts";
import "./style.css";

export type FollowAlongAction =
  "start" | "finish" | "upload" | "query" | "save" | "cancel" | "abandon" | "verify";

type Control = readonly [action: FollowAlongAction, label: string];

interface FollowAlongViewState {
  readonly message: string;
  readonly primary?: Control;
  readonly secondary?: Control;
  readonly durationMs?: number;
  readonly amplitude?: number;
}

export function recordingControls(flow: RecordingFlow, abandoning: boolean): FollowAlongViewState {
  const cancel: Control = ["cancel", "取消本段录音"];
  const message = flow.message;
  switch (flow.phase) {
    case "checking":
    case "ready":
    case "starting":
      return { message: message || "正在准备麦克风…", secondary: cancel };
    case "recording":
      return {
        message: "正在录音",
        primary: ["finish", "停止录音"],
        secondary: cancel,
        durationMs: flow.durationMs,
        amplitude: flow.levels.at(-1),
      };
    case "encoding":
      return { message, secondary: cancel };
    case "review":
      return {
        message: flow.fitsUpload ? "确认后上传本段录音。" : "请缩短这段录音后重录。",
        primary: flow.fitsUpload ? ["upload", "确认上传"] : undefined,
        secondary: cancel,
        durationMs: flow.durationMs,
      };
    case "reserving":
    case "uploading":
    case "completing":
    case "processing":
      return {
        message,
        secondary: abandoning ? undefined : ["cancel", "取消上传"],
      };
    case "upload-error":
      return {
        message,
        primary: abandoning ? ["cancel", "重试取消"] : ["upload", "重试原上传"],
        secondary: abandoning ? undefined : ["cancel", "取消上传"],
      };
    case "job-error":
      return {
        message,
        primary: ["query", "查询原处理结果"],
        secondary: ["cancel", abandoning ? "重试取消" : "取消上传"],
      };
    case "cancelling":
      return { message };
    case "cancel-error":
      return {
        message,
        primary: ["cancel", "重试取消"],
        secondary: ["abandon", "放弃本页保存"],
      };
    case "succeeded":
      return abandoning
        ? {
            message: "录音已经处理完成。本页跟读尚未保存。",
            primary: ["cancel", "放弃保存"],
          }
        : {
            message: "录音处理完成，可以保存到本页跟读。",
            primary: ["save", "保存本页跟读"],
            secondary: ["cancel", "放弃保存"],
          };
    default:
      return { message, primary: ["start", "重新录音"] };
  }
}

export class FollowAlongView {
  readonly element = el("div", undefined, "reading-follow-along");
  private readonly status = notice("");
  private readonly meter = el("meter");
  private readonly time = el("time");
  private readonly readout = el("div", undefined, "follow-along-readout");
  private readonly actions = el("div", undefined, "follow-along-actions");
  private readonly primary: HTMLButtonElement;
  private readonly secondary: HTMLButtonElement;
  private primaryAction: Control | undefined;
  private secondaryAction: Control | undefined;

  constructor(perform: (action: FollowAlongAction) => void) {
    this.primary = action(
      "",
      () => this.primaryAction && perform(this.primaryAction[0]),
      "primary",
    );
    this.secondary = action(
      "",
      () => this.secondaryAction && perform(this.secondaryAction[0]),
      "secondary",
    );
    this.primary.dataset.focus = "follow-along-action";
    this.secondary.dataset.focus = "follow-along-alternative";
    this.status.setAttribute("aria-atomic", "true");
    this.meter.min = 0;
    this.meter.max = 1;
    this.meter.setAttribute("aria-label", "录音音量");
    this.time.setAttribute("aria-live", "off");
    this.readout.append(this.time, this.meter);
    this.actions.append(this.primary, this.secondary);
    this.element.append(this.status, this.readout, this.actions);
  }

  show(state: FollowAlongViewState): void {
    if (this.status.textContent !== state.message) this.status.textContent = state.message;
    this.status.hidden = !state.message;
    this.readout.hidden = state.durationMs === undefined;
    if (state.durationMs !== undefined) {
      const seconds = Math.floor(state.durationMs / 1000);
      const display = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
      const label = `录音用时 ${display}`;
      if (this.time.textContent !== label) this.time.textContent = label;
      this.time.dateTime = `PT${seconds}S`;
    }
    this.meter.hidden = state.amplitude === undefined;
    this.meter.value = state.amplitude ?? 0;
    this.primaryAction = state.primary;
    this.secondaryAction = state.secondary;
    this.actions.hidden = !state.primary && !state.secondary;
    this.showControl(this.primary, state.primary);
    this.showControl(this.secondary, state.secondary);
  }

  private showControl(button: HTMLButtonElement, control: Control | undefined): void {
    button.hidden = !control;
    button.disabled = !control;
    const label = control?.[1] ?? "";
    if (button.textContent !== label) button.textContent = label;
  }
}
