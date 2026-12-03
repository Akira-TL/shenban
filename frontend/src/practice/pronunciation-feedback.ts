import { isList, isTimestamp, isUuid, nullable, sameId } from "../grants/api/primitives.ts";
import { object } from "../plans/contracts.ts";
import { control } from "../training-delivery/page.ts";
import type { PracticeItem } from "./api/catalog.ts";
import type { TrainingAttempt } from "./api/sessions.ts";
import {
  accessDenied,
  boundChild,
  PracticeError,
  practiceError,
  request,
} from "./api/transport.ts";
import type { ChildBinding } from "./api/transport.ts";
import { PracticeDialog } from "./interactions/dialog.ts";
import { FeedbackAudio } from "./feedback-audio.ts";
import { ui } from "./view.ts";

const reasons = {
  SKIPPED: "这一题已跳过，可以继续练下一题。",
  NO_RECORDING: "这次没有收到有效录音，可以回到本题再试。",
  NO_AUDIO: "这段录音没有检测到声音，可以再录一次。",
  RECORDING_PROCESSING_FAILED: "录音暂时无法处理，可以回到本题重试。",
  RECORDING_UNAVAILABLE: "本次录音暂时无法读取。",
  MATERIAL_UNAVAILABLE: "本题的评估材料暂时无法核验。",
  SCORER_UNAVAILABLE: "发音评估暂时不可用，本次练习记录已保留。",
  POLICY_UNAVAILABLE: "当前录音还没有适用的已批准发音评估。",
  EVIDENCE_UNAVAILABLE: "本次练习已记录，还没有可核验的评分。",
  INSUFFICIENT_SIGNAL: "这段录音暂不足以评估，可以重新录制。",
  TOO_SHORT: "这段录音太短，可以说完整再结束。",
  NOISE_DETECTED: "这段录音的噪声较多，可以换个安静的地方再录。",
  MULTIPLE_SPEAKERS: "这段录音里听到了多个人，可以一个人再试一次。",
} as const;

interface Segment {
  readonly targetId: string;
  readonly startMs: number;
  readonly endMs: number;
  readonly label: string;
  readonly result: "practised" | "needs_practice";
  readonly suggestion: string | null;
  readonly syllableDemoAssetId?: string | null;
}

interface Evaluation {
  readonly evaluationId: string;
  readonly evaluatedAt: string;
  readonly score: number;
  readonly scaleMin: number;
  readonly scaleMax: number;
  readonly scaleLabel: string;
  readonly modelLabel: string;
  readonly modelVersionId: string;
  readonly policyVersionId: string;
  readonly validationReportId: string;
  readonly professionalApprovalId: string;
  readonly segments: readonly Segment[];
}

interface Feedback {
  readonly trainingSessionId: string;
  readonly attemptId: string;
  readonly contentVersionId: string;
  readonly itemId: string;
  readonly attemptStatus: TrainingAttempt["status"];
  readonly recordingId: string | null;
  readonly recordingDurationMs: number | null;
  readonly evaluationStatus: "scored" | "unscored";
  readonly reason: keyof typeof reasons | null;
  readonly receiptId: string | null;
  readonly canRequestEvaluation: boolean;
  readonly evaluation: Evaluation | null;
}

const panel = {
  root: control("practice-feedback-pronunciation", HTMLElement),
  status: control("practice-evaluation-status", HTMLParagraphElement),
  score: control("practice-feedback-score", HTMLDivElement),
  demo: control("practice-feedback-demo", HTMLButtonElement),
  own: control("practice-feedback-own", HTMLButtonElement),
  media: control("practice-feedback-media", HTMLParagraphElement),
  evaluate: control("practice-feedback-evaluate", HTMLButtonElement),
  parts: control("practice-feedback-parts", HTMLDivElement),
};

function text(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function number(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function segment(value: unknown): value is Segment {
  return (
    object(value) &&
    isUuid(value.targetId) &&
    number(value.startMs) &&
    number(value.endMs) &&
    Number.isSafeInteger(value.startMs) &&
    Number.isSafeInteger(value.endMs) &&
    value.startMs >= 0 &&
    value.startMs < value.endMs &&
    text(value.label) &&
    (value.result === "practised" || value.result === "needs_practice") &&
    nullable(value.suggestion, text) &&
    (value.syllableDemoAssetId === undefined || nullable(value.syllableDemoAssetId, isUuid))
  );
}

function evaluation(value: unknown): value is Evaluation {
  return (
    object(value) &&
    isUuid(value.evaluationId) &&
    isTimestamp(value.evaluatedAt) &&
    isUuid(value.modelVersionId) &&
    isUuid(value.policyVersionId) &&
    isUuid(value.validationReportId) &&
    isUuid(value.professionalApprovalId) &&
    text(value.modelLabel) &&
    text(value.scaleLabel) &&
    number(value.score) &&
    number(value.scaleMin) &&
    number(value.scaleMax) &&
    value.scaleMin < value.scaleMax &&
    value.scaleMin <= value.score &&
    value.score <= value.scaleMax &&
    isList(value.segments, segment)
  );
}

function feedback(value: unknown): value is Feedback {
  if (
    !object(value) ||
    !isUuid(value.trainingSessionId) ||
    !isUuid(value.attemptId) ||
    !isUuid(value.itemId) ||
    !isUuid(value.contentVersionId) ||
    !nullable(value.recordingId, isUuid) ||
    !nullable(value.receiptId, isUuid) ||
    typeof value.canRequestEvaluation !== "boolean" ||
    !["valid", "unscored", "invalid", "skipped"].includes(String(value.attemptStatus))
  )
    return false;
  const duration = value.recordingDurationMs;
  if (
    value.recordingId === null
      ? duration !== null
      : !number(duration) || !Number.isSafeInteger(duration) || duration <= 0
  )
    return false;
  if (value.evaluationStatus === "scored")
    return (
      evaluation(value.evaluation) &&
      typeof duration === "number" &&
      value.reason === null &&
      value.evaluation.segments.every((item) => item.endMs <= duration)
    );
  return (
    value.evaluationStatus === "unscored" &&
    value.evaluation === null &&
    typeof value.reason === "string" &&
    Object.hasOwn(reasons, value.reason)
  );
}

export function clearPronunciationFeedback(): void {
  panel.root.hidden = true;
  panel.score.hidden = true;
  panel.own.hidden = panel.demo.hidden = panel.evaluate.hidden = true;
  panel.parts.replaceChildren();
  panel.score.replaceChildren();
  panel.media.textContent = panel.status.textContent = "";
}

function wording(value: string): HTMLParagraphElement {
  const node = document.createElement("p");
  node.textContent = value;
  return node;
}

function audioButton(label: string, play: () => void, signal: AbortSignal): HTMLButtonElement {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "delivery-button";
  button.textContent = label;
  button.addEventListener("click", play, { signal });
  return button;
}

function scoreDetails(evaluation: Evaluation): HTMLElement {
  const output = document.createElement("section");
  output.className = "practice-score";
  const score = evaluation.score.toLocaleString("zh-CN", { maximumFractionDigits: 2 });
  const ring = document.createElement("div");
  ring.className = "practice-score-ring";
  ring.style.setProperty(
    "--practice-score-target",
    `${
      (100 * (evaluation.score - evaluation.scaleMin)) / (evaluation.scaleMax - evaluation.scaleMin)
    }%`,
  );
  const value = document.createElement("strong");
  value.textContent = score;
  ring.append(value);
  const meter = document.createElement("meter");
  meter.className = "practice-score-meter";
  meter.min = evaluation.scaleMin;
  meter.max = evaluation.scaleMax;
  meter.value = evaluation.score;
  meter.setAttribute("aria-label", `${evaluation.scaleLabel} ${score}`);
  const proof = document.createElement("details");
  const title = document.createElement("summary");
  title.textContent = "查看评估依据";
  proof.append(
    title,
    wording(`模型 ${evaluation.modelLabel} · ${evaluation.modelVersionId}`),
    wording(`评估规则 ${evaluation.policyVersionId}`),
    wording(`适用性验证 ${evaluation.validationReportId}`),
    wording(`专业批准 ${evaluation.professionalApprovalId}`),
  );
  output.append(
    ring,
    meter,
    wording(`${evaluation.scaleLabel} · ${evaluation.scaleMin} 至 ${evaluation.scaleMax}`),
    proof,
  );
  return output;
}

export function mountPronunciationFeedback(
  child: ChildBinding,
  attempt: TrainingAttempt,
  item: PracticeItem | undefined,
  signal: AbortSignal,
  denied: (error: unknown) => void,
): void {
  const modal = new PracticeDialog(signal);
  const dialog = control("practice-dialog", HTMLDialogElement);
  const path = `/training-sessions/${attempt.trainingSessionId}/attempts/${attempt.attemptId}/pronunciation`;
  let recordingId = item ? attempt.recordingId : null;
  let current: Feedback | null = null;
  let key: string | null = null;
  let pending = false;
  let comparisonStatus: HTMLParagraphElement | null = null;
  const audio = new FeedbackAudio(child, signal, (text, kind) => {
    if (comparisonStatus) comparisonStatus.textContent = text;
    else panel.media.textContent = text;
    panel.demo.textContent = kind === "demo" ? "停止整题示范" : "听本题示范";
    panel.own.textContent = kind === "own" ? "停止录音试听" : "听本次录音";
  });
  function stopComparison(): void {
    if (!comparisonStatus) return;
    comparisonStatus = null;
    audio.stop();
  }
  dialog.addEventListener("cancel", stopComparison, { signal });
  dialog.addEventListener(
    "close",
    () => {
      if (!dialog.open) stopComparison();
    },
    { signal },
  );
  panel.root.hidden = false;
  panel.demo.hidden = !item?.audioUrl;
  panel.own.hidden = !recordingId;
  panel.demo.addEventListener(
    "click",
    () => {
      if (item?.audioUrl) audio.demo(item.audioUrl);
    },
    { signal },
  );
  panel.own.addEventListener(
    "click",
    () => {
      if (recordingId) audio.own(recordingId);
    },
    { signal },
  );

  function compare(part: Segment, evaluationId: string): void {
    if (pending || signal.aborted || current?.evaluation?.evaluationId !== evaluationId) return;
    audio.stop();
    const choices: HTMLElement[] = [];
    if (part.syllableDemoAssetId) {
      const source = `/api/v1${path}/${evaluationId}/syllables/${part.targetId}/${part.syllableDemoAssetId}`;
      choices.push(audioButton("听音节标准示范", () => audio.syllable(source), signal));
    } else {
      choices.push(wording("这个音节暂时没有可播放的已审核示范。"));
    }
    const recording = recordingId;
    if (recording)
      choices.push(audioButton("听这段录音", () => audio.own(recording, part), signal));
    const wholeDemo = item?.audioUrl;
    if (wholeDemo) choices.push(audioButton("听本题示范", () => audio.demo(wholeDemo), signal));
    comparisonStatus = wording("");
    comparisonStatus.setAttribute("role", "status");
    choices.push(comparisonStatus);
    modal.show(
      `${part.label} · 发音片段`,
      part.suggestion ?? "可以听一听，再慢慢跟读。",
      [{ label: "返回反馈", run: stopComparison }],
      choices,
    );
  }

  function render(value: Feedback): void {
    if (comparisonStatus) {
      stopComparison();
      modal.close();
    }
    current = value;
    if (recordingId && value.recordingId === null) audio.stop();
    recordingId = value.recordingId;
    panel.own.hidden = !recordingId;
    panel.status.textContent = value.reason ? reasons[value.reason] : "";
    panel.status.hidden = !value.reason;
    ui.reasons.hidden = true;
    const canReload =
      value.recordingId !== null &&
      value.reason !== null &&
      [
        "MATERIAL_UNAVAILABLE",
        "SCORER_UNAVAILABLE",
        "POLICY_UNAVAILABLE",
        "EVIDENCE_UNAVAILABLE",
      ].includes(value.reason);
    panel.evaluate.hidden = !value.canRequestEvaluation && !canReload;
    panel.evaluate.textContent = value.canRequestEvaluation ? "重新评估" : "重新读取评估";
    panel.score.hidden = !value.evaluation;
    const result = value.evaluation;
    if (!result) {
      panel.score.replaceChildren();
      panel.parts.replaceChildren();
      return;
    }
    ui.feedbackStatus.textContent = "本次发音评估";
    panel.score.replaceChildren(scoreDetails(result));
    panel.parts.replaceChildren(
      ...result.segments.map((part) => {
        const button = document.createElement("button");
        button.className = "delivery-button";
        button.type = "button";
        button.textContent = `${part.label} · ${part.result === "needs_practice" ? "可以再练" : "查看片段"}`;
        button.setAttribute("aria-haspopup", "dialog");
        button.addEventListener("click", () => compare(part, result.evaluationId), { signal });
        return button;
      }),
    );
  }

  async function load(evaluate: boolean): Promise<void> {
    if (pending || signal.aborted) return;
    pending = true;
    panel.evaluate.disabled = true;
    panel.status.hidden = false;
    panel.status.textContent = evaluate ? "正在核对评估结果…" : "正在读取本次评估…";
    try {
      const scope = await boundChild(signal, child);
      const write = evaluate
        ? { body: {}, csrf: scope.meta.csrfToken, key: (key ??= crypto.randomUUID()) }
        : undefined;
      const { data } = await request(path, 200, feedback, signal, write);
      if (
        !sameId(data.trainingSessionId, attempt.trainingSessionId) ||
        !sameId(data.attemptId, attempt.attemptId) ||
        !sameId(data.itemId, attempt.itemId) ||
        !sameId(data.contentVersionId, attempt.contentVersionId) ||
        (data.recordingId !== null &&
          (attempt.recordingId === null || !sameId(data.recordingId, attempt.recordingId)))
      )
        throw new PracticeError("返回的评估不属于本次练习。");
      if (evaluate && (data.receiptId !== null || data.reason !== "SCORER_UNAVAILABLE")) key = null;
      render(data);
    } catch (error) {
      if (signal.aborted) return;
      if (accessDenied(error)) {
        audio.stop();
        denied(error);
        return;
      }
      panel.status.textContent =
        error instanceof PracticeError && error.status === 404
          ? "本次练习已保留，暂时无法读取发音评估。"
          : practiceError(error);
      panel.evaluate.hidden = !attempt.recordingId;
      panel.evaluate.textContent = current?.canRequestEvaluation ? "重新评估" : "重新读取评估";
    } finally {
      pending = false;
      if (!signal.aborted) panel.evaluate.disabled = false;
    }
  }
  panel.evaluate.addEventListener(
    "click",
    () => {
      audio.stop();
      void load(current?.canRequestEvaluation === true);
    },
    { signal },
  );
  void load(false);
}
