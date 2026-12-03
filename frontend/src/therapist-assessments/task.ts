import { sameId } from "../grants/api/primitives.ts";
import { PlanError } from "../plans/api.ts";
import { control, statusText } from "../plans/navigation.ts";
import {
  canCancel,
  currentQuestion,
  entryAction,
  scaleMayHaveChanged,
  stateConflict,
} from "./actions.ts";
import { CancelDialog } from "./cancel-dialog.ts";
import { assessmentStatuses, assessmentTypes, scaleKinds } from "./contracts.ts";
import type { AssessmentDetail, TransitionAction } from "./contracts.ts";
import { TaskActions, taskIsEditable } from "./task-actions.ts";
import { TaskEditor } from "./task-editor.ts";
import { TaskLeaveDialog } from "./task-leave.ts";
import { therapistReportsPath } from "./report-link.ts";
import { assessmentPath, mountWorkspace } from "./workspace.ts";

const root = control("assessment-task", HTMLElement);
const type = control("assessment-task-type", HTMLElement);
const state = control("assessment-task-state", HTMLElement);
const scale = control("assessment-task-scale", HTMLElement);
const reason = control("assessment-task-reason", HTMLElement);
const answers = control("assessment-task-answers", HTMLElement);
const cancelLabel = control("assessment-cancel-label", HTMLElement);
const cancelReason = control("assessment-task-cancel-reason", HTMLElement);
const position = control("assessment-position", HTMLElement);
const progress = control("assessment-progress", HTMLProgressElement);
const questionTitle = control("assessment-question-title", HTMLElement);
const prompt = control("assessment-question-prompt", HTMLElement);
const target = control("assessment-question-target", HTMLElement);
const required = control("assessment-question-required", HTMLElement);
const questionMessage = control("assessment-question-message", HTMLElement);
const scoringStatus = control("assessment-scoring-status", HTMLElement);
const review = control("assessment-review", HTMLElement);
const reviewLabel = control("assessment-review-label", HTMLElement);
const reviewPicker = control("assessment-review-question", HTMLSelectElement);
const complete = control("assessment-complete", HTMLButtonElement);
const report = control("assessment-report", HTMLAnchorElement);
const loading = control("assessment-task-loading", HTMLElement);
const feedback = control("assessment-task-feedback", HTMLElement);
const retry = control("assessment-task-retry", HTMLButtonElement);
const buttons = {
  start: control("assessment-start", HTMLButtonElement),
  resume: control("assessment-resume", HTMLButtonElement),
  pause: control("assessment-pause", HTMLButtonElement),
  cancel: control("assessment-task-cancel", HTMLButtonElement),
};
const cancellation = new CancelDialog();
const leaveDialog = new TaskLeaveDialog(runAutosaves);
const editor = new TaskEditor({
  observationEdited: scheduleAutosave,
  scoreSelected(score) {
    pendingScore = score;
    runAutosaves();
  },
  scoreRejected(error) {
    pendingScore = undefined;
    feedback.textContent = statusText(error);
  },
  save: () => saveAnswer("save"),
  advance: () => saveAnswer("next"),
  discard() {
    cancelAutosaves();
    delete feedback.dataset.errorCode;
    feedback.textContent = "已撤销本题未保存的修改。";
  },
});

type Operation = TransitionAction | "autosave" | "score" | "save" | "next" | "complete";

let active: TaskActions | null = null;
let detail: AssessmentDetail | null = null;
let operation: { readonly action: Operation; readonly result: Promise<boolean> } | null = null;
let observationAutosave: ReturnType<typeof setTimeout> | "due" | undefined;
let pendingScore: number | null | undefined;
let reviewMode: "correction" | "history" | null = null;
let reviewQuestionId = "";

function clear(): void {
  active = null;
  detail = null;
  operation = null;
  cancelAutosaves();
  editor.clear();
  cancellation.dismiss();
  leaveDialog.close();
  clearReview();
  delete feedback.dataset.errorCode;
  root.hidden = true;
  root.removeAttribute("data-assessment-id");
  for (const label of [
    type,
    state,
    scale,
    reason,
    answers,
    cancelReason,
    position,
    prompt,
    target,
    required,
    scoringStatus,
    questionMessage,
    feedback,
    loading,
  ]) {
    label.textContent = "";
  }
  retry.hidden = true;
  progress.hidden = true;
  progress.removeAttribute("value");
  questionMessage.hidden = true;
  scoringStatus.hidden = true;
  updateButtons();
}

function isCurrent(work: TaskActions): boolean {
  return active === work && !work.context.signal.aborted;
}

function updateButtons(): void {
  const task = detail?.assessment;
  const available = detail?.scaleAvailable === true;
  const entry = task && entryAction(task, available);
  buttons.start.hidden = entry !== "start";
  buttons.resume.hidden = entry !== "resume";
  buttons.pause.hidden = task?.status !== "in_progress";
  buttons.cancel.hidden = !task || !canCancel(task);
  complete.hidden = !available || task?.status !== "in_progress" || task.cursor !== null;
  const reportPath =
    task?.status === "completed" && task.reportId
      ? therapistReportsPath(task.orgId, task.childId, task.reportId)
      : null;
  report.hidden = reportPath === null;
  report.href = reportPath ?? "/therapist/reports";
  const samples = control("assessment-samples", HTMLAnchorElement);
  samples.hidden = !task;
  samples.href = task
    ? `/therapist/samples?${new URLSearchParams({
        orgId: task.orgId,
        childId: task.childId,
        assessmentId: task.assessmentId,
        from: "assessment",
      })}`
    : "/therapist/samples";
  for (const button of [...Object.values(buttons), complete]) {
    button.disabled = operation !== null;
  }
  const action = operation?.action;
  reviewPicker.disabled = !!action && !isAutosave(action);
  if (!detail) editor.setMode("transition");
  else if (!action) editor.setMode("idle");
  else if (isAutosave(action)) editor.setMode("autosave");
  else if (action === "save") editor.setMode("save");
  else editor.setMode("transition");
}

function render(work: TaskActions, value: AssessmentDetail, fromReceipt = false): void {
  if (!isCurrent(work)) return;
  detail = value;
  const task = value.assessment;
  root.dataset.assessmentId = task.assessmentId;
  type.textContent = assessmentTypes[task.type];
  state.textContent = assessmentStatuses[task.status];
  state.dataset.status = task.status;
  const version = value.scaleAvailable ? value.scaleSnapshot?.version : undefined;
  scale.textContent =
    `${task.scaleTitle} · ${scaleKinds[task.scaleKind]}` +
    (version === undefined ? "" : ` · 第 ${version} 版`);
  reason.textContent = task.reason;
  answers.textContent = `${value.answers.length} 项`;
  cancelLabel.hidden = task.cancelReason === null;
  cancelReason.hidden = task.cancelReason === null;
  cancelReason.textContent = task.cancelReason ?? "";

  const questions = value.scaleAvailable ? (value.scaleSnapshot?.questions ?? []) : [];
  const current = currentQuestion(value);
  const editable = taskIsEditable(value);
  const historical = task.status === "completed" || task.status === "cancelled";
  questionTitle.textContent = historical ? "已保存作答" : "当前题目";
  if (historical && questions.length) showReview(value, "history");
  else if (!editable || task.cursor !== null || reviewMode === "history") clearReview();
  const reviewedIndex = questions.findIndex((question) =>
    sameId(question.questionId, reviewQuestionId),
  );
  const reviewed = questions[reviewedIndex];
  const question = historical ? reviewed : (current?.question ?? reviewed);
  const questionId = question?.questionId;
  const total = questions.length;
  const traversed =
    total > 0 && task.cursor === null && task.status !== "pending" && task.status !== "cancelled";
  prompt.textContent = question?.prompt ?? "";
  target.textContent = question?.target ? `目标 · ${question.target}` : "";
  required.textContent = question?.required ? "必答题" : "";
  const number = reviewed ? reviewedIndex + 1 : current?.number;
  position.textContent = number
    ? `第 ${number} 题 / 共 ${total} 题`
    : traversed
      ? `题目进度 ${total} / ${total}`
      : "";
  progress.hidden = !current && !traversed;
  if (!progress.hidden) {
    progress.max = total;
    progress.value = current ? current.number - 1 : total;
  }

  questionMessage.hidden = question !== undefined;
  questionMessage.textContent = !value.scaleAvailable
    ? "该量表版本当前不可用。任务记录只读。"
    : !question
      ? endMessage(task.status, traversed)
      : "";
  scoringStatus.hidden = !value.scaleAvailable || value.scoring !== null;
  scoringStatus.textContent =
    task.scaleKind === "demonstration" ? "演示量表 · 未评分" : "本量表当前没有获准的数字评分规则。";

  const { scope, signal } = work.context;
  editor.show(
    question && questionId
      ? {
          scope,
          signal,
          questionId,
          prompt: question.prompt,
          assessmentId: task.assessmentId,
          mutable: editable,
          canAdvance: editable && !!current,
          last: current?.number === total,
          mediaAvailable: (editable && !!current) || (historical && !!reviewed),
          scoring: value.scoring,
          answer: value.answers.find((answer) => sameId(answer.questionId, questionId)) ?? null,
        }
      : null,
    fromReceipt,
  );
  cancellation.sync(task);
  updateButtons();
  root.hidden = false;
}

function endMessage(status: AssessmentDetail["assessment"]["status"], traversed: boolean): string {
  if (status === "completed") return "评估已完成。";
  if (status === "cancelled") return "评估已取消。";
  if (traversed) return "已到达逐题作答末尾，可以检查评估是否完整。";
  return "当前任务没有已定位的题目。";
}

function clearReview(): void {
  reviewMode = null;
  reviewQuestionId = "";
  reviewPicker.replaceChildren();
  review.hidden = true;
}

function showReview(value: AssessmentDetail, mode: "correction" | "history" = "correction"): void {
  if (reviewMode === mode) return;
  const questions = value.scaleSnapshot?.questions ?? [];
  const options: HTMLOptionElement[] = [];
  for (const [index, question] of questions.entries()) {
    if (
      mode === "history" &&
      !value.answers.some((answer) => sameId(answer.questionId, question.questionId))
    )
      continue;
    options.push(new Option(`第 ${index + 1} 题 · ${question.prompt}`, question.questionId));
  }
  if (!options.length) {
    clearReview();
    return;
  }
  reviewPicker.replaceChildren(new Option("请选择题目", ""), ...options);
  reviewMode = mode;
  reviewLabel.textContent = mode === "history" ? "查看已保存作答" : "复核或补录题目";
  reviewQuestionId = mode === "history" ? (options[0]?.value ?? "") : "";
  reviewPicker.value = reviewQuestionId;
  review.hidden = false;
}

async function load(work: TaskActions, keepForm = false): Promise<boolean> {
  if (!isCurrent(work)) return false;
  detail = null;
  if (!keepForm) root.hidden = true;
  updateButtons();
  loading.textContent = "正在读取评估任务…";
  retry.hidden = true;
  try {
    const result = await work.read();
    if (!isCurrent(work)) return false;
    render(work, result);
    loading.textContent = "";
    return true;
  } catch (error) {
    if (!isCurrent(work) || work.context.rejectAccess(error)) return false;
    loading.textContent = statusText(error);
    retry.hidden = false;
    return false;
  }
}

function isAutosave(action: Operation): boolean {
  return action === "autosave" || action === "score";
}

function perform(
  action: Operation,
  submit: (work: TaskActions, value: AssessmentDetail) => Promise<void>,
): Promise<boolean> {
  const work = active;
  const value = detail;
  if (!work || !value || operation || !isCurrent(work)) return Promise.resolve(false);
  if (!isAutosave(action)) cancelAutosaves();
  delete feedback.dataset.errorCode;
  const result = Promise.resolve().then(() => submitOperation(work, value, action, submit));
  operation = { action, result };
  updateButtons();
  feedback.textContent =
    action === "score"
      ? "正在保存评分…"
      : action === "autosave" || action === "save"
        ? "正在保存作答…"
        : "正在提交评估…";
  return result;
}

async function submitOperation(
  work: TaskActions,
  value: AssessmentDetail,
  action: Operation,
  submit: (work: TaskActions, value: AssessmentDetail) => Promise<void>,
): Promise<boolean> {
  try {
    if (!isCurrent(work)) return false;
    await submit(work, value);
    return isCurrent(work);
  } catch (error) {
    if (!isCurrent(work)) return false;
    if (action === "complete" && completionFailure(error)) {
      feedback.dataset.errorCode = error.code ?? "";
      feedback.textContent = error.message;
      if (error.code === "ASSESSMENT_INCOMPLETE" && detail) showReview(detail);
    } else if (stateConflict(error) || scaleMayHaveChanged(error)) {
      cancelAutosaves();
      work.resetRetries();
      feedback.textContent = statusText(error);
      if ((await load(work, true)) && editor.dirty) {
        feedback.textContent += " 已读取最新题目与作答，请核对后保存草稿。";
      }
    } else if (!work.context.rejectAccess(error)) {
      feedback.textContent = statusText(error);
    }
    if (action === "cancel") throw error;
    return false;
  } finally {
    if (isCurrent(work)) {
      operation = null;
      updateButtons();
      runAutosaves();
    }
  }
}

function completionFailure(error: unknown): error is PlanError {
  return (
    error instanceof PlanError &&
    ((error.status === 422 && error.code === "ASSESSMENT_INCOMPLETE") ||
      (error.status === 409 && error.code === "ASSESSMENT_RULE_UNAVAILABLE"))
  );
}

function cancelObservationAutosave(): void {
  if (observationAutosave !== "due") clearTimeout(observationAutosave);
  observationAutosave = undefined;
}

function cancelAutosaves(): void {
  cancelObservationAutosave();
  pendingScore = undefined;
}

function scheduleAutosave(): void {
  cancelObservationAutosave();
  if (!detail || !taskIsEditable(detail) || editor.observationEdit() === undefined) return;
  observationAutosave = setTimeout(() => {
    observationAutosave = "due";
    runAutosaves();
  }, 800);
}

function runAutosaves(): void {
  const questionId = editor.questionId;
  if (operation || leaveDialog.open || !detail || !taskIsEditable(detail) || !questionId) return;
  const score = pendingScore;
  pendingScore = undefined;
  if (score !== undefined && score !== editor.savedScore) {
    void perform("score", async (work, value) => {
      const saved = await work.answer(value, questionId, { score }, false);
      if (!isCurrent(work)) return;
      render(work, saved, true);
      feedback.textContent = score === null ? "已清除评分。" : `评分 ${score} 已保存。`;
    });
  } else if (observationAutosave === "due") {
    observationAutosave = undefined;
    saveAnswer("autosave");
  }
}

async function saveObservation(
  work: TaskActions,
  value: AssessmentDetail,
  questionId: string,
): Promise<AssessmentDetail> {
  const observation = editor.observationEdit();
  if (observation === undefined) return value;
  const saved = await work.answer(value, questionId, { observation }, false);
  render(work, saved, true);
  return saved;
}

async function saveOtherFields(
  work: TaskActions,
  value: AssessmentDetail,
  questionId: string,
  advance: boolean,
): Promise<AssessmentDetail> {
  const fields = editor.otherEdits();
  if (!advance && Object.keys(fields).length === 0) return value;
  const saved = await work.answer(value, questionId, fields, advance);
  render(work, saved, true);
  return saved;
}

function saveAnswer(action: "autosave" | "save" | "next"): void {
  const questionId = editor.questionId;
  if (!questionId || !detail || !taskIsEditable(detail)) return;
  if (action === "autosave" && editor.observationEdit() === undefined) return;
  if (action === "next" && !sameId(detail.assessment.cursor ?? "", questionId)) return;
  void perform(action, async (work, value) => {
    const observed = await saveObservation(work, value, questionId);
    if (!isCurrent(work)) return;
    if (action !== "autosave") {
      await saveOtherFields(work, observed, questionId, action === "next");
    }
    if (!isCurrent(work)) return;
    if (action === "next") {
      feedback.textContent = "";
      (detail?.assessment.cursor ? prompt : questionMessage).focus();
    } else {
      if (action === "save") feedback.textContent = "作答已保存。";
      else if (editor.observationEdit() !== undefined)
        feedback.textContent = "还有未保存的观察修改。";
      else
        feedback.textContent = editor.dirty
          ? "观察记录已保存。还有未保存的作答。"
          : "观察记录已保存。";
    }
  });
}

async function change(action: TransitionAction, reasonText?: string): Promise<void> {
  if (!detail || ((action === "start" || action === "resume") && !detail.scaleAvailable)) return;
  await perform(action, async (work, value) => {
    const saved = action === "pause" && value.scaleAvailable ? await saveDraft(work, value) : value;
    if (!isCurrent(work)) return;
    const { actions, scope } = work.context;
    const result = await actions.change(saved.assessment, action, reasonText);
    if (!isCurrent(work)) return;
    if (action === "pause" || action === "cancel") {
      render(work, { ...saved, assessment: result });
      if (action === "pause") location.assign(assessmentPath(scope.orgId, scope.childId));
      else feedback.textContent = "评估任务已取消。";
      return;
    }
    feedback.textContent = "";
    await load(work);
  });
}

async function saveDraft(work: TaskActions, value: AssessmentDetail): Promise<AssessmentDetail> {
  const questionId = editor.questionId;
  if (!questionId) return value;
  const observed = await saveObservation(work, value, questionId);
  if (!isCurrent(work)) return observed;
  return saveOtherFields(work, observed, questionId, false);
}

function hasUnconfirmedDraft(): boolean {
  const action = operation?.action;
  return editor.dirty || pendingScore !== undefined || (!!action && isAutosave(action));
}

function confirmDeparture(leave: () => void): boolean {
  const work = active;
  if (!work || !isCurrent(work) || !hasUnconfirmedDraft()) return false;
  leaveDialog.ask({
    prepare: (save) => prepareDeparture(work, save),
    leave: () => {
      if (isCurrent(work)) leave();
    },
  });
  return true;
}

async function prepareDeparture(work: TaskActions, save: boolean): Promise<boolean> {
  cancelAutosaves();
  const pending = operation?.result;
  if (pending && !(await pending.catch(() => false)) && save) return false;
  if (!isCurrent(work)) return false;
  if (!save) {
    editor.discardDraft();
    return true;
  }
  if (!editor.dirty) return true;
  if (!detail) {
    const questionId = editor.questionId;
    if (!(await load(work, true)) || editor.questionId !== questionId) return false;
  }
  if (!detail || !taskIsEditable(detail)) return false;
  const saved = await perform("save", async (current, value) => {
    await saveDraft(current, value);
  });
  if (!saved) return false;
  if (editor.dirty) {
    feedback.textContent = "仍有未保存的作答，请保存后再离开。";
    return false;
  }
  feedback.textContent = "作答已保存。";
  return true;
}

for (const action of ["start", "resume", "pause"] as const) {
  buttons[action].addEventListener("click", () => void change(action));
}
buttons.cancel.addEventListener("click", () => {
  if (!active || !detail || !canCancel(detail.assessment) || operation !== null) return;
  cancelAutosaves();
  cancellation.open(detail.assessment, active.context.child.nickname, (_, reasonText) =>
    change("cancel", reasonText),
  );
});
complete.addEventListener("click", () => {
  if (!detail || !taskIsEditable(detail) || detail.assessment.cursor !== null) return;
  void perform("complete", async (work, value) => {
    const saved = await saveDraft(work, value);
    if (!isCurrent(work)) return;
    const receipt = await work.complete(saved);
    if (!isCurrent(work)) return;
    render(work, {
      ...saved,
      assessment: {
        ...saved.assessment,
        status: receipt.assessmentStatus,
        revision: receipt.assessmentRevision,
        reportId: receipt.reportDraftId,
      },
    });
    feedback.textContent = receipt.reportDraftId
      ? "评估已完成，报告草稿已生成。"
      : "评估已完成，可回看已保存作答。";
    if (receipt.reportDraftId && work.context.child.scopes?.includes("report.read")) {
      location.assign(report.href);
    }
  });
});
reviewPicker.addEventListener("change", () => {
  if (!active || !detail || !reviewMode || reviewPicker.disabled) return;
  const requested = reviewPicker.value;
  const select = () => {
    if (!active || !detail || !reviewMode) return;
    cancelAutosaves();
    reviewQuestionId = requested;
    reviewPicker.value = requested;
    render(active, detail);
  };
  if (confirmDeparture(select)) {
    reviewPicker.value = reviewQuestionId;
    return;
  }
  select();
});
retry.addEventListener("click", () => {
  if (active && !retry.hidden) void load(active, !root.hidden);
});

for (const id of [
  "assessment-brand",
  "assessment-home",
  "assessment-directory",
  "assessment-list-link",
  "assessment-back",
  "assessment-samples",
]) {
  const link = control(id, HTMLAnchorElement);
  link.addEventListener("click", (event) => {
    if (
      event.defaultPrevented ||
      event.button !== 0 ||
      event.altKey ||
      event.ctrlKey ||
      event.metaKey ||
      event.shiftKey
    )
      return;
    const path = link.href;
    if (confirmDeparture(() => location.assign(path))) event.preventDefault();
  });
}

for (const id of ["assessment-org", "assessment-child"]) {
  const picker = control(id, HTMLSelectElement);
  picker.addEventListener("change", (event) => {
    if (!active) return;
    const requested = picker.value;
    if (
      !confirmDeparture(() => {
        picker.value = requested;
        picker.dispatchEvent(new Event("change", { bubbles: true }));
      })
    )
      return;
    event.stopImmediatePropagation();
    const { scope } = active.context;
    picker.value = id === "assessment-org" ? scope.orgId : scope.childId;
  });
}

window.addEventListener("beforeunload", (event) => {
  if (!hasUnconfirmedDraft()) return;
  event.preventDefault();
  event.returnValue = true;
});

mountWorkspace("task", {
  clear,
  show(current) {
    active = new TaskActions(current);
    if (current.assessmentId) void load(active);
  },
});
