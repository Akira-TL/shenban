import { action, el, icon } from "../../reading/ui/dom.ts";
import type { RecordingFlow } from "../../recording-upload/flow.ts";
import type { CaptureAudio } from "./audio.ts";
import { sampleMediaPath } from "./api.ts";
import type { CheckResult, QualityReport, SampleView } from "./contracts.ts";
import type { CaptureFlow, QualityState } from "./flow.ts";

const checks = [
  { field: "volume", label: "音量", glyph: "speaker-high" },
  { field: "noise", label: "背景声估计", glyph: "waveform" },
  { field: "duration", label: "时长", glyph: "clock" },
] as const;

const checkLabels: Readonly<Record<CheckResult, string>> = {
  pass: "通过",
  fail: "未通过",
  unknown: "无法判断",
};

const reasons = new Map([
  ["NO_AUDIO", "没有录到声音，请靠近麦克风后再试。"],
  ["SILENCE", "这段录音没有声音，请靠近麦克风后再试。"],
  ["VOLUME_TOO_LOW", "这次声音有点轻，可以靠近麦克风一些。"],
  ["PEAK_TOO_HIGH", "这次的声音太响，可以用平常说话的音量。"],
  ["CLIPPING_EXCESSIVE", "声音太响的部分有失真，可以离麦克风稍远一些再试。"],
  ["BACKGROUND_NOISE_UNKNOWN", "这次无法判断背景声，可以在安静的地方再试。"],
  ["BACKGROUND_NOISE_HIGH", "这次环境声音有点大，可以换个安静的地方再试。"],
  ["DURATION_TOO_SHORT", "这次录音有点短，请读完题目再结束。"],
  ["DURATION_TOO_LONG", "这次录音有点长，读完题目就可以结束。"],
]);

const number = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 3 });

function qualityDetails(report: QualityReport): HTMLElement {
  const details = el("details", undefined, "capture-details");
  const metrics = el("dl", undefined, "capture-metrics");
  const value = (reading: number | null, unit: string) =>
    reading === null ? "无法测得" : number.format(reading) + unit;
  const { rmsDbfs, peakDbfs, noiseFloorDbfs, sampleRate, clippedFraction } = report.metrics;
  const measurements = [
    ["算法版本", report.algorithmVersion],
    ["平均电平", value(rmsDbfs, " dBFS")],
    ["峰值电平", value(peakDbfs, " dBFS")],
    ["背景声电平", value(noiseFloorDbfs, " dBFS")],
    ["采样率", value(sampleRate, " Hz")],
    ["削波比例", value(clippedFraction === null ? null : clippedFraction * 100, "%")],
  ] as const;
  for (const [name, reading] of measurements) {
    metrics.append(el("dt", name), el("dd", reading));
  }
  details.append(el("summary", "查看检查数据"), metrics);
  return details;
}

type QualityAction = "confirm" | "retry" | "advance";
interface Presentation {
  readonly title: string;
  readonly tone: "waiting" | "accepted" | "attention";
  readonly message?: string;
  readonly sample?: SampleView;
  readonly action?: QualityAction;
  readonly label?: string;
  readonly retake?: boolean;
}

function uploadState(recording: RecordingFlow): Presentation {
  switch (recording.phase) {
    case "upload-error":
      return {
        title: "暂未核实上传结果",
        tone: "attention",
        action: "retry",
        label: "重试本次上传",
      };
    case "job-error":
      return {
        title: "暂未读到录音处理结果",
        tone: "attention",
        action: "retry",
        label: "重新查询录音",
      };
    case "failed":
    case "cancelled":
    case "interrupted":
    case "unavailable":
      return { title: "这段录音暂不可用", tone: "attention", retake: true };
    default:
      return { title: "正在处理录音", tone: "waiting" };
  }
}

function sampleState(sample: SampleView): Presentation {
  if (sample.status === "accepted") {
    return {
      title: sample.confirmed ? "这段录音已确认" : "这段录音可以使用",
      tone: "accepted",
      sample,
      retake: true,
      action: sample.confirmed ? "advance" : "confirm",
      label: sample.confirmed ? "继续采集" : "确认并继续",
    };
  }
  if (sample.status === "rejected")
    return {
      title: "录音质量未通过",
      tone: "attention",
      message: "重录本题后可以再提交检查。",
      sample,
      retake: true,
    };
  return {
    title: "质量检查未能完成",
    tone: "attention",
    message: "可以重新读取这次检查结果，或重新录制本题。",
    sample,
    retake: true,
    action: "retry",
    label: "重新读取检查结果",
  };
}

function presentation(state: QualityState, recording: RecordingFlow): Presentation {
  switch (state.phase) {
    case "upload":
      return uploadState(recording);
    case "checking-upload":
      return { title: "正在核对录音条件", tone: "waiting" };
    case "retry-upload":
      return {
        title: "暂未核实录音条件",
        tone: "attention",
        action: "retry",
        label: "重试本次上传",
      };
    case "submission-failed":
      return { title: "这段录音未能提交检查", tone: "attention", retake: true };
    case "submitting":
    case "checking":
      return { title: "正在检查录音", tone: "waiting" };
    case "retry-submission":
      return {
        title: "暂未核实检查请求",
        tone: "attention",
        action: "retry",
        label: "重试本次提交",
      };
    case "retry-check":
      return {
        title: "暂未读到检查结果",
        tone: "attention",
        action: "retry",
        label: "重新读取检查结果",
      };
    case "result":
      return sampleState(state.sample);
    case "confirming":
      return { title: "正在确认这段录音", tone: "waiting", sample: state.request.sample };
    case "retry-confirm":
      return {
        title: "暂未核实确认结果",
        tone: "attention",
        sample: state.request.sample,
        action: "retry",
        label: "重新核对确认结果",
      };
  }
}

export class QualityView {
  readonly element = el("section", undefined, "quality-view");
  private readonly mark = el("div", undefined, "quality-mark");
  private readonly headline = el("h2", undefined, "quality-headline");
  private readonly dimensions = el("div", undefined, "quality-dimensions");
  private readonly explanation = el("div", undefined, "quality-explanation");
  private readonly audioStatus = el("p", undefined, "capture-feedback");
  private readonly message = el("p", undefined, "capture-feedback");
  private readonly previousHint = el("p", undefined, "capture-feedback");
  private readonly preview = action("", () => this.play(false), "capture-outline");
  private readonly prior = action("", () => this.play(true), "capture-outline quality-prior");
  private readonly primary = action("", () => this.run(), "primary");
  private readonly retake: HTMLButtonElement;
  private readonly later: HTMLButtonElement;
  private display: Presentation | null = null;
  private report: QualityReport | null = null;
  private tone: Presentation["tone"] | null = null;
  private readonly previewLabel = el("span");
  private readonly priorLabel = el("span");

  constructor(
    private readonly flow: CaptureFlow,
    private readonly audio: CaptureAudio,
    leave: () => void,
    private readonly backLabel: string,
    rerecord: () => void,
    private readonly confirm: () => void,
  ) {
    this.headline.setAttribute("aria-live", "polite");
    this.audioStatus.setAttribute("role", "status");
    this.message.setAttribute("role", "status");
    this.previousHint.textContent = "原录音仍计入进度，会保留到你确认新的录音。";
    this.preview.append(icon("play"), this.previewLabel);
    this.prior.append(icon("play"), this.priorLabel);
    this.retake = action("重录本题", rerecord, "capture-outline");
    this.retake.setAttribute("aria-haspopup", "dialog");
    this.later = action(backLabel, leave, "later");
    const actions = el("div", undefined, "quality-actions");
    actions.append(this.primary, this.retake, this.later);
    this.element.append(
      this.mark,
      this.headline,
      this.dimensions,
      this.explanation,
      this.preview,
      this.prior,
      this.audioStatus,
      this.message,
      this.previousHint,
      actions,
    );
  }

  private run(): void {
    this.audio.stop();
    switch (this.display?.action) {
      case "retry":
        this.flow.retry();
        break;
      case "confirm":
        this.confirm();
        break;
      case "advance":
        this.flow.advance();
        break;
    }
  }

  private play(previous: boolean): void {
    const sample = previous ? this.flow.previous : this.display?.sample;
    if (sample) this.audio.toggle(sampleMediaPath(sample), previous ? "原录音" : "这段录音");
  }

  private showReport(report: QualityReport | null): void {
    if (report === this.report) return;
    this.report = report;
    this.dimensions.replaceChildren();
    this.explanation.replaceChildren();
    if (!report) return;
    const list = el("ul", undefined, "quality-checks surface");
    for (const { field, label, glyph } of checks) {
      const result = report.checks[field];
      const row = el("li");
      const name = el("span", label);
      if (field === "duration")
        name.append(el("small", `${number.format(report.metrics.durationMs / 1000)} 秒`));
      const badge = el("span", checkLabels[result], "quality-badge");
      badge.dataset.result = result;
      row.append(icon(glyph), name, badge);
      list.append(row);
    }
    this.dimensions.append(list);
    if (report.reasons.length) {
      const notes = el("ul", undefined, "quality-reasons");
      const labels = new Set(
        report.reasons.map(
          (reason) =>
            reasons.get(reason) ??
            (/\p{Script=Han}/u.test(reason) ? reason : "请重新录制这段声音。"),
        ),
      );
      for (const label of labels) notes.append(el("li", label));
      this.explanation.append(notes);
    }
    this.explanation.append(qualityDetails(report));
  }

  render(state: QualityState): void {
    const display = presentation(state, this.flow.recording);
    const toSamples = this.flow.goesToSamples;
    this.display =
      display.action === "confirm" && toSamples
        ? { ...display, label: "确认并查看样本" }
        : display.action === "advance" && toSamples
          ? { ...display, label: "查看样本" }
          : display;
    if (this.tone !== display.tone) {
      this.tone = display.tone;
      this.mark.dataset.tone = display.tone;
      this.mark.replaceChildren(
        icon(
          display.tone === "accepted"
            ? "check"
            : display.tone === "attention"
              ? "info"
              : "hourglass",
        ),
      );
    }
    if (this.headline.textContent !== display.title) this.headline.textContent = display.title;
    const message =
      this.flow.message ||
      display.message ||
      (state.phase === "upload" ? this.flow.recording.message : "");
    if (this.message.textContent !== message) this.message.textContent = message;
    if (this.audioStatus.textContent !== this.audio.message)
      this.audioStatus.textContent = this.audio.message;
    this.showReport(display.sample?.quality ?? null);
    const path = display.sample ? sampleMediaPath(display.sample) : null;
    const previous = this.flow.previous;
    const old = previous ? sampleMediaPath(previous) : null;
    this.preview.hidden = !path;
    this.prior.hidden = !old || !path || old === path;
    this.preview.disabled = this.prior.disabled = state.phase === "confirming";
    this.previewLabel.textContent =
      path && this.audio.active === path ? "停止试听" : "试听这段录音";
    this.priorLabel.textContent = old && this.audio.active === old ? "停止试听" : "试听已确认录音";
    this.preview.setAttribute("aria-pressed", String(path !== null && this.audio.active === path));
    this.prior.setAttribute("aria-pressed", String(old !== null && this.audio.active === old));
    this.previousHint.hidden = !old || old === path;
    this.primary.textContent = this.display.label ?? "";
    this.primary.hidden = !this.display.action;
    this.retake.hidden = !display.retake;
    this.later.textContent = display.sample?.status === "rejected" ? "稍后继续" : this.backLabel;
  }
}
