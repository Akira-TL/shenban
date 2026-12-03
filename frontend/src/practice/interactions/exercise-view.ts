import type { RecordingFlow } from "../../recording-upload/flow.ts";
import type { PracticeContent, PracticeItem } from "../api/catalog.ts";
import type { TrainingAttempt } from "../api/sessions.ts";
import type { PracticeDialog } from "./dialog.ts";
import { cancelInitialQuestionFade, ui } from "../view.ts";

export function showWordSelection(
  dialog: PracticeDialog,
  words: readonly PracticeItem[],
  current: PracticeItem,
  choose: (word: PracticeItem) => void,
): void {
  const choices = words.map((word) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "delivery-button";
    button.textContent = `${word.text} · ${word.pinyin}${word === current ? " · 当前词语" : ""}`;
    button.addEventListener(
      "click",
      () => {
        dialog.close();
        choose(word);
        ui.target.focus();
      },
      { once: true },
    );
    return button;
  });
  dialog.show(
    "选择词语",
    choices.length > 1
      ? "可以看看其他词语，或回到当前这一题。"
      : "这个课程目前有一个已审核的词语。",
    [{ label: "返回当前练习", run: () => ui.target.focus() }],
    choices,
  );
}

interface RecoveryActions {
  readonly skip: () => void;
  readonly rest: () => void;
  readonly demo: () => void;
  readonly record: () => void;
}

export function showRecordingRecovery(
  dialog: PracticeDialog,
  kind: PracticeContent["kind"],
  reason: string,
  actions: RecoveryActions,
): void {
  const title =
    kind === "words"
      ? "这段录音暂时无法使用"
      : kind === "finals"
        ? "先休息一下也可以"
        : "没有收到有效录音";
  const alternative =
    kind === "words"
      ? { label: "跳过本题", run: actions.skip }
      : kind === "finals"
        ? { label: "先休息", run: actions.rest }
        : { label: "先听示范", run: actions.demo };
  dialog.show(title, `${reason} 可以再试一次。`, [
    { label: "返回本题", run: () => ui.target.focus() },
    alternative,
    { label: kind === "finals" ? "重新开始" : "重新录制", run: actions.record, primary: true },
  ]);
}

interface ExerciseView {
  readonly content: PracticeContent;
  readonly item: PracticeItem;
  readonly flow: RecordingFlow | undefined;
  readonly last: TrainingAttempt | undefined;
  readonly demo: { readonly rate: number; readonly playing: boolean } | null;
  readonly dialog: boolean;
  readonly paused: boolean;
  readonly pending: boolean;
  readonly mediaPending: boolean;
  readonly saving: boolean;
  readonly usable: boolean;
  readonly deadlineReached: boolean;
  readonly holding: boolean;
  readonly canRecord: boolean;
  readonly canSubmitEmpty: boolean;
  readonly clipBusy: boolean;
  readonly canNavigate: boolean;
  readonly canChooseItem: boolean;
  readonly demoCompleted: boolean;
  readonly unavailableDemo: boolean;
  readonly message: string;
  readonly reminder: string;
}

export function renderExercise(state: ExerciseView): void {
  const { flow, last, canNavigate } = state;
  const recording = flow?.phase === "recording";
  const reviewing = flow?.phase === "review";
  const position = state.content.items.indexOf(state.item);
  const microphone = !!navigator.mediaDevices?.getUserMedia && typeof AudioContext !== "undefined";
  if (state.content.kind === "initials" && state.paused && !ui.exercise.hidden)
    cancelInitialQuestionFade();
  ui.exercise.hidden = state.paused;
  ui.paused.hidden = !state.paused;
  ui.pausedMessage.textContent =
    state.dialog && state.paused
      ? "本题会留在这里，回来可以继续练。已经提交的练习记录也会保留。"
      : "";
  ui.rest.hidden = state.paused || state.deadlineReached;
  ui.rest.disabled = !!state.dialog && (state.saving || !!state.pending || state.mediaPending);
  ui.demo.disabled = !canNavigate || !state.item.audioUrl;
  ui.slow.disabled = ui.demo.disabled;
  ui.slow.hidden = state.content.kind !== "words";
  const scenario = state.item.kind === "scenario";
  ui.demoLabel.textContent =
    state.demo?.rate === 1 ? "停止试听" : scenario ? "听提问" : "听标准发音";
  ui.slow.textContent = state.demo?.rate === 0.75 ? "停止慢速试听" : "慢速试听";

  ui.mic.disabled = state.deadlineReached || !state.usable || (!recording && !state.canRecord);
  ui.hold.hidden = !scenario;
  ui.hold.disabled =
    state.deadlineReached || !state.usable || (!recording && !state.holding && !state.canRecord);
  ui.hold.textContent = state.holding ? "松开结束" : recording ? "结束录音" : "按住说话";
  ui.mic.dataset.recording = String(recording);
  ui.micIcon.className = recording ? "ph-bold ph-stop" : "ph-bold ph-microphone";
  ui.micLabel.textContent = recording
    ? "结束录音"
    : state.flow || last
      ? "重新录音"
      : scenario
        ? "录下我的回答"
        : "开始跟读";
  ui.duration.hidden = !recording && !reviewing;
  if (flow && !ui.duration.hidden)
    ui.duration.textContent = `${(flow.durationMs / 1000).toFixed(1)} 秒`;
  ui.submit.hidden = state.deadlineReached || !reviewing || flow?.fitsUpload !== true;
  ui.empty.hidden = !state.canSubmitEmpty || !!state.demo;
  ui.cancel.hidden = !state.clipBusy || !!state.pending;
  ui.retry.hidden =
    state.saving ||
    (!state.pending && flow?.phase !== "upload-error" && flow?.phase !== "job-error");
  ui.retry.textContent = state.pending
    ? "查询并重试保存"
    : flow?.phase === "job-error"
      ? "查询录音处理"
      : "重试上传";

  const mediaMessage = statusMessage(state, microphone);
  const syllableDemo = state.content.kind === "syllables" ? state.demo : null;
  ui.demoCompanion.toggleAttribute("data-playing", syllableDemo?.playing === true);
  const companionMessage = syllableDemo ? mediaMessage : "";
  if (ui.demoCompanionStatus.textContent !== companionMessage)
    ui.demoCompanionStatus.textContent = companionMessage;
  const recordingMessage = syllableDemo ? "" : mediaMessage;
  if (ui.mediaStatus.textContent !== recordingMessage)
    ui.mediaStatus.textContent = recordingMessage;
  ui.reminder.hidden = !state.reminder;
  if (ui.reminder.textContent !== state.reminder) ui.reminder.textContent = state.reminder;
  ui.attemptStatus.hidden = !canNavigate && !state.deadlineReached;
  ui.receipt.hidden = !last || ui.attemptStatus.hidden;
  ui.previous.disabled = !state.canChooseItem || position === 0;
  const atEnd = position + 1 >= state.content.items.length;
  const answered = !scenario || last?.status === "unscored" || last?.status === "skipped";
  ui.next.disabled = !state.canChooseItem || atEnd || !answered;
  const maySkip = state.item.kind !== "scenario" || state.item.allowSkip;
  ui.skip.disabled = !canNavigate || !maySkip || typeof crypto.randomUUID !== "function";
  ui.skip.hidden = !maySkip;
  ui.finish.disabled = state.deadlineReached ? !state.usable : !canNavigate;
  ui.finish.textContent = state.deadlineReached
    ? "查看训练总结"
    : scenario && atEnd
      ? "查看情景练习总结"
      : "结束本次练习";
  ui.hintOpen.disabled = !canNavigate;
  for (const button of ui.choices.querySelectorAll("button"))
    button.disabled = !state.canChooseItem;
}

function statusMessage(state: ExerciseView, microphone: boolean): string {
  if (state.demo) return state.demo.playing ? "正在播放本题示范。" : "正在打开本题示范…";
  if (state.saving) return "正在保存本次练习…";
  if (state.message) return state.message;
  if (state.flow?.phase === "recording") return "正在录音，说完后点结束。";
  if (state.flow?.message) return state.flow.message;
  const notes = [
    !microphone ? "当前浏览器环境无法使用麦克风。" : "",
    !state.item.audioUrl || state.unavailableDemo ? "本题的示范音频暂不可用。" : "",
    state.content.kind === "initials" && state.item.audioUrl && !state.demoCompleted
      ? "先听完本题示范，再开始跟读。"
      : "",
  ];
  return notes.filter(Boolean).join(" ");
}
