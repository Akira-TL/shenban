import type { IdentityResponse } from "../account/contracts.ts";
import { sameId } from "../grants/api/primitives.ts";
import { PlanError } from "../plans/api.ts";
import { sameSession } from "../plans/navigation.ts";
import { readIdentity, verifyScope } from "./access.ts";
import { completeAssessment, readAssessment, writeAssessmentAnswer } from "./api.ts";
import type { AssessmentWrite } from "./api.ts";
import type {
  AnswerFields,
  AnswerInput,
  AssessmentCompleted,
  AssessmentDetail,
} from "./contracts.ts";
import type { AssessmentContext } from "./workspace.ts";

export function taskIsEditable(detail: AssessmentDetail): boolean {
  return detail.scaleAvailable && detail.assessment.status === "in_progress";
}

export class TaskActions {
  private identity: IdentityResponse | null = null;
  private readonly pending = new Map<string, string>();

  constructor(readonly context: AssessmentContext) {}

  async read(): Promise<AssessmentDetail> {
    const { scope, assessmentId, actions, signal } = this.context;
    if (!assessmentId) throw new PlanError("请从评估任务列表重新打开任务。", 422);
    const identity = await readIdentity(signal);
    if (this.identity && !sameSession(this.identity, identity)) {
      throw new PlanError("账号会话已更换，请重新核对机构和儿童。", 401);
    }
    const detail = await readAssessment(scope, assessmentId, signal);
    if (!this.identity && taskIsEditable(detail)) await actions.reopen(detail.assessment);
    signal.throwIfAborted();
    this.identity = identity;
    return detail;
  }

  async answer(
    detail: AssessmentDetail,
    questionId: string,
    fields: AnswerFields,
    advance: boolean,
  ): Promise<AssessmentDetail> {
    this.requireEditable(detail);
    const input: AnswerInput = {
      ...fields,
      expectedRevision: detail.assessment.revision,
      ...(advance ? { advance: true } : {}),
    };
    const key = JSON.stringify(["answer", questionId, input]);
    const result = await this.submit(key, (receipt, signal) =>
      writeAssessmentAnswer(detail, questionId, input, receipt, signal),
    );
    const answers = detail.answers.filter((answer) => !sameId(answer.questionId, questionId));
    if (result.answer) answers.push(result.answer);
    return {
      ...detail,
      answers,
      assessment: {
        ...detail.assessment,
        cursor: result.cursor,
        revision: result.assessmentRevision,
      },
    };
  }

  async complete(detail: AssessmentDetail): Promise<AssessmentCompleted> {
    this.requireEditable(detail);
    const task = detail.assessment;
    if (task.cursor !== null) {
      throw new PlanError("请先提交当前题目。", 409, "STATE_TRANSITION_INVALID");
    }
    const key = JSON.stringify(["complete", task.revision]);
    return this.submit(key, (receipt, signal) => completeAssessment(task, receipt, signal));
  }

  resetRetries(): void {
    this.pending.clear();
  }

  private requireEditable(detail: AssessmentDetail): void {
    const { scope, assessmentId } = this.context;
    const task = detail.assessment;
    if (
      !assessmentId ||
      !sameId(task.assessmentId, assessmentId) ||
      !sameId(task.orgId, scope.orgId) ||
      !sameId(task.childId, scope.childId)
    ) {
      throw new PlanError("评估任务与当前儿童或机构不一致。", 403);
    }
    if (!taskIsEditable(detail)) {
      throw new PlanError("请重新核对当前任务与量表。", 409, "STATE_TRANSITION_INVALID");
    }
  }

  private async submit<T>(
    key: string,
    send: (receipt: AssessmentWrite, signal: AbortSignal) => Promise<T>,
  ): Promise<T> {
    const { scope, signal } = this.context;
    if (!this.identity) throw new PlanError("请先读取当前评估任务。", 409);
    const csrfToken = await verifyScope(scope, this.identity, signal);
    signal.throwIfAborted();
    const operationId = this.pending.get(key) ?? crypto.randomUUID();
    this.pending.set(key, operationId);
    const result = await send({ csrfToken, operationId }, signal);
    signal.throwIfAborted();
    this.resetRetries();
    return result;
  }
}
