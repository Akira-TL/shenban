import { control, statusText } from "../plans/navigation.ts";
import {
  canCancel,
  currentQuestion,
  entryAction,
  scaleMayHaveChanged,
  stateConflict,
} from "./actions.ts";
import { readAssessment } from "./api.ts";
import { CancelDialog } from "./cancel-dialog.ts";
import { assessmentStatuses, assessmentTypes, scaleKinds } from "./contracts.ts";
import type { Assessment, AssessmentDetail, TransitionAction } from "./contracts.ts";
import { assessmentPath, mountWorkspace } from "./workspace.ts";
import type { AssessmentContext } from "./workspace.ts";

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
const prompt = control("assessment-question-prompt", HTMLElement);
const target = control("assessment-question-target", HTMLElement);
const required = control("assessment-question-required", HTMLElement);
const questionMessage = control("assessment-question-message", HTMLElement);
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

let context: AssessmentContext | null = null;
let detail: AssessmentDetail | null = null;
let saving = false;

function clearDetails(): void {
  detail = null;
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
  ]) {
    label.textContent = "";
  }
  progress.hidden = true;
  progress.removeAttribute("value");
  questionMessage.hidden = true;
  questionMessage.textContent = "";
  updateButtons();
}

function clear(): void {
  context = null;
  clearDetails();
  cancellation.dismiss();
  retry.hidden = true;
  feedback.textContent = "";
  loading.textContent = "";
  saving = false;
}

function updateButtons(): void {
  const task = detail?.assessment;
  const entry = task && entryAction(task, detail?.scaleAvailable === true);
  buttons.start.hidden = entry !== "start";
  buttons.resume.hidden = entry !== "resume";
  buttons.pause.hidden = task?.status !== "in_progress";
  buttons.cancel.hidden = !task || !canCancel(task);
  for (const button of Object.values(buttons)) button.disabled = saving;
}

function render(value: AssessmentDetail): void {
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

  const current = currentQuestion(value);
  prompt.textContent = current?.question.prompt ?? "";
  target.textContent = current?.question.target ? `目标 · ${current.question.target}` : "";
  required.textContent = current?.question.required ? "必答题" : "";
  position.textContent = current ? `第 ${current.number} 题 / 共 ${current.total} 题` : "";
  progress.hidden = !current;
  if (current) {
    progress.max = current.total;
    progress.value = current.number;
  }

  questionMessage.hidden = current !== null;
  questionMessage.textContent = !value.scaleAvailable
    ? "该量表版本当前不可用，可查看任务记录。"
    : current === null
      ? "当前任务没有已定位的题目。"
      : "";
  cancellation.sync(task);
  updateButtons();
  root.hidden = false;
}

async function load(current: AssessmentContext): Promise<void> {
  if (!current.assessmentId || current.signal.aborted) return;
  clearDetails();
  loading.textContent = "正在读取评估任务…";
  retry.hidden = true;
  try {
    const result = await readAssessment(current.scope, current.assessmentId, current.signal);
    if (current.signal.aborted) return;
    render(result);
    loading.textContent = "";
  } catch (error) {
    if (current.signal.aborted || current.rejectAccess(error)) return;
    loading.textContent = statusText(error);
    retry.hidden = false;
  }
}

async function change(
  task: Assessment,
  action: TransitionAction,
  reasonText?: string,
): Promise<void> {
  const current = context;
  if (!current || saving) return;
  saving = true;
  updateButtons();
  feedback.textContent = "正在提交评估状态…";
  try {
    await current.actions.change(task, action, reasonText);
    if (current.signal.aborted) return;
    if (action === "pause") {
      location.assign(assessmentPath(current.scope.orgId, current.scope.childId));
      return;
    }
    feedback.textContent = action === "cancel" ? "评估任务已取消。" : "";
    await load(current);
  } catch (error) {
    if (current.signal.aborted) return;
    const scaleChanged = (action === "start" || action === "resume") && scaleMayHaveChanged(error);
    if (stateConflict(error) || scaleChanged) {
      feedback.textContent = statusText(error);
      await load(current);
    } else if (!current.rejectAccess(error)) {
      feedback.textContent = statusText(error);
    }
    if (action === "cancel") throw error;
  } finally {
    if (!current.signal.aborted) {
      saving = false;
      updateButtons();
    }
  }
}

for (const action of ["start", "resume", "pause"] as const) {
  buttons[action].addEventListener("click", () => {
    if (detail) void change(detail.assessment, action);
  });
}
buttons.cancel.addEventListener("click", () => {
  if (!context || !detail || saving) return;
  cancellation.open(detail.assessment, context.child.nickname, (task, reasonText) =>
    change(task, "cancel", reasonText),
  );
});
retry.addEventListener("click", () => {
  if (context) void load(context);
});

mountWorkspace("task", {
  clear,
  show(current) {
    context = current;
    void load(current);
  },
});
