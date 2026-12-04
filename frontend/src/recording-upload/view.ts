import type { RecordingFlow } from "./flow.ts";
import type { RecordingPhase } from "./contracts.ts";

function node<K extends keyof HTMLElementTagNameMap>(tag: K, className: string, text?: string) {
  const item = document.createElement(tag);
  item.className = className;
  if (text) item.textContent = text;
  return item;
}

function button(label: string, className: string): HTMLButtonElement {
  const item = node("button", className, label);
  item.type = "button";
  return item;
}

const titles: Record<RecordingPhase, string> = {
  closed: "录音",
  checking: "准备录音",
  unavailable: "暂时无法录音",
  ready: "准备好就说吧",
  starting: "正在打开麦克风",
  recording: "正在录音",
  encoding: "正在整理录音",
  review: "提交这段录音？",
  reserving: "准备上传",
  uploading: "正在上传",
  completing: "正在提交",
  processing: "录音处理中",
  "upload-error": "上传尚未完成",
  "job-error": "暂未取得任务状态",
  cancelling: "正在取消",
  "cancel-error": "取消结果待核对",
  succeeded: "录音已就绪",
  failed: "录音处理失败",
  cancelled: "已停止本次操作",
  interrupted: "录音已中断",
};

export class RecordingView {
  readonly dialog = node("dialog", "c02-dialog");
  readonly back = button("返回", "c02-back");
  readonly hold = button("", "c02-mic");
  readonly action = button("点按开始录音", "c02-primary");
  readonly cancel = button("取消录音", "c02-secondary");
  readonly device = button("使用外接麦克风", "c02-link c02-device-trigger");
  readonly devicePanel = node("div", "c02-device-panel");
  readonly text = button("打字表达", "c02-link");
  readonly phrases = button("快捷短语", "c02-link");
  private readonly title = node("h2", "c02-title");
  private readonly scene = node("p", "c02-scene");
  private readonly timer = node("output", "c02-time", "00:00");
  private readonly wave = node("div", "c02-wave");
  private readonly bars = Array.from({ length: 31 }, () => node("i", "c02-bar"));
  private readonly help = node("p", "c02-help");

  constructor() {
    this.dialog.setAttribute("aria-labelledby", "c02-title");
    this.dialog.setAttribute("aria-describedby", "c02-help");
    const header = node("header", "c02-header");
    this.back.setAttribute("aria-label", "返回");
    const backIcon = node("i", "ph-duotone ph-caret-left");
    backIcon.setAttribute("aria-hidden", "true");
    this.back.replaceChildren(backIcon);
    header.append(this.back, node("strong", "", "声伴"));
    this.hold.setAttribute("aria-label", "按住录音，松开结束，上滑取消");
    const mic = node("i", "ph-duotone ph-microphone");
    mic.setAttribute("aria-hidden", "true");
    this.hold.append(mic);
    this.title.id = "c02-title";
    this.title.tabIndex = -1;
    this.title.setAttribute("aria-live", "polite");
    this.timer.setAttribute("role", "timer");
    this.timer.setAttribute("aria-label", "已收到的录音时长");
    this.wave.setAttribute("aria-hidden", "true");
    this.wave.append(...this.bars);
    this.help.id = "c02-help";
    this.help.setAttribute("role", "status");
    const body = node("div", "c02-body");
    body.append(this.title, this.scene, this.hold, this.timer, this.wave, this.help);
    const footer = node("footer", "c02-actions");
    const alternatives = node("div", "c02-alternatives");
    alternatives.append(this.text, this.phrases, this.device);
    footer.append(this.action, this.cancel, alternatives);
    this.devicePanel.hidden = true;
    this.dialog.append(header, body, this.devicePanel, footer);
  }

  focus(): void {
    this.title.focus({ preventScroll: true });
  }

  setScene(label: string): void {
    this.scene.textContent = label;
    this.scene.hidden = !label;
  }

  setDeviceMode(enabled: boolean): void {
    this.devicePanel.hidden = !enabled;
    if (enabled) {
      this.dialog.dataset.captureSource = "device";
      this.dialog.removeAttribute("aria-labelledby");
      this.dialog.removeAttribute("aria-describedby");
      this.dialog.setAttribute("aria-label", "外设录音");
    } else {
      this.devicePanel.replaceChildren();
      delete this.dialog.dataset.captureSource;
      this.dialog.setAttribute("aria-labelledby", "c02-title");
      this.dialog.setAttribute("aria-describedby", "c02-help");
      this.dialog.removeAttribute("aria-label");
    }
  }

  render(flow: RecordingFlow, sliding: boolean): void {
    const phase = flow.phase;
    this.dialog.dataset.phase = phase;
    const setText = (element: HTMLElement, value: string) => {
      if (element.textContent !== value) element.textContent = value;
    };
    const canStart = ["ready", "failed", "interrupted", "cancelled"].includes(phase);
    const active = phase === "recording" || phase === "starting";
    this.hold.setAttribute("aria-disabled", String(!canStart && !active));
    this.hold.tabIndex = canStart || active ? 0 : -1;
    setText(this.title, sliding ? "松开即可取消" : titles[phase]);
    const ms = flow.durationMs;
    const seconds = Math.floor(ms / 1000);
    setText(
      this.timer,
      `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`,
    );
    this.timer.hidden = !active && ms === 0;
    this.wave.hidden = flow.levels.length === 0;
    const start = this.bars.length - flow.levels.length;
    this.bars.forEach((bar, i) => {
      const level = flow.levels[i - start];
      bar.style.height = `${level === undefined ? 0 : 2 + Math.min(1, Math.sqrt(level) * 2) * 46}px`;
    });
    let help = flow.message;
    if (phase === "ready")
      help = "主动开始后才使用麦克风识别语音。可以按住说话、松开结束，也可以点按开始和结束。";
    if (phase === "interrupted")
      help = [flow.message, "这段未提交的录音不会上传。可以重新录音，也可以返回对话。"]
        .filter(Boolean)
        .join(" ");
    if (phase === "recording")
      help = sliding
        ? "移回麦克风可继续录音。"
        : !flow.levels.length
          ? "等待麦克风返回声音…"
          : Math.max(...flow.levels) < 0.006
            ? "声音很轻，可以靠近麦克风。松开结束，上滑取消。"
            : "松开结束，上滑取消。";
    setText(this.help, help);
    this.help.classList.toggle(
      "c02-help--quiet",
      phase === "recording" && help === "松开结束，上滑取消。",
    );
    setText(
      this.action,
      canStart
        ? phase === "ready"
          ? "点按开始录音"
          : "重新录音"
        : phase === "recording"
          ? "结束录音"
          : phase === "review"
            ? "确认提交录音"
            : phase === "upload-error"
              ? "重试原提交"
              : phase === "job-error"
                ? "查询原任务"
                : phase === "cancel-error"
                  ? "重新请求取消"
                  : phase === "unavailable"
                    ? "重新核对"
                    : "返回表达",
    );
    this.action.hidden =
      !canStart &&
      ![
        "recording",
        "review",
        "upload-error",
        "job-error",
        "cancel-error",
        "succeeded",
        "unavailable",
      ].includes(phase);
    this.cancel.hidden = !flow.needsConfirmation || phase === "cancelling";
    this.device.hidden = !(canStart || phase === "unavailable") || sliding;
    setText(
      this.cancel,
      phase === "review"
        ? "丢弃并重录"
        : active || phase === "encoding"
          ? "取消录音"
          : "取消本次提交",
    );
  }
}
