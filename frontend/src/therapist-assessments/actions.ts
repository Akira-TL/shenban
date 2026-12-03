import type { IdentityResponse } from "../account/contracts.ts";
import { sameId } from "../grants/api/primitives.ts";
import { PlanError } from "../plans/api.ts";
import { verifyScope } from "./access.ts";
import { createAssessment, readAssessment, transitionAssessment } from "./api.ts";
import type {
  Assessment,
  AssessmentDetail,
  CreateAssessment,
  Scope,
  Transition,
  TransitionAction,
} from "./contracts.ts";

export function entryAction(
  assessment: Assessment,
  available: boolean,
): "start" | "resume" | "open" | null {
  if (!available) return null;
  if (assessment.status === "pending") return "start";
  if (assessment.status === "paused") return "resume";
  return assessment.status === "in_progress" ? "open" : null;
}

export function canCancel(assessment: Assessment): boolean {
  return assessment.status !== "completed" && assessment.status !== "cancelled";
}

export function currentQuestion(detail: AssessmentDetail) {
  const { scaleAvailable, scaleSnapshot, assessment } = detail;
  if (!scaleAvailable || !scaleSnapshot || assessment.cursor === null) return null;
  const cursor = assessment.cursor;
  const index = scaleSnapshot.questions.findIndex((question) =>
    sameId(question.questionId, cursor),
  );
  const question = scaleSnapshot.questions[index];
  return question ? { question, number: index + 1, total: scaleSnapshot.questions.length } : null;
}

export function stateConflict(error: unknown): boolean {
  return (
    error instanceof PlanError &&
    (error.code === "REVISION_CONFLICT" || error.code === "STATE_TRANSITION_INVALID")
  );
}

export function scaleMayHaveChanged(error: unknown): boolean {
  return error instanceof PlanError && (error.status === 404 || error.status === 410);
}

function unavailable(): PlanError {
  return new PlanError("当前量表版本已不可用。", 409, "STATE_TRANSITION_INVALID");
}

function changed(): PlanError {
  return new PlanError("评估进度已变化，请核对最新状态。", 409, "REVISION_CONFLICT");
}

function canChange(detail: AssessmentDetail, action: TransitionAction): boolean {
  if (action === "cancel") return canCancel(detail.assessment);
  if (action === "pause") return detail.assessment.status === "in_progress";
  return entryAction(detail.assessment, detail.scaleAvailable) === action;
}

function validatedReason(input: string, field: "评估" | "取消"): string {
  const reason = input.trim().normalize("NFC");
  if (!reason) throw new PlanError(`请填写${field}原因。`, 422);
  if ([...reason].length > 1000) throw new PlanError(`${field}原因最多可填 1000 个字符。`, 422);
  return reason;
}

export class AssessmentActions {
  private readonly pending = new Map<string, string>();

  constructor(
    private readonly scope: Scope,
    private readonly identity: IdentityResponse,
    private readonly signal: AbortSignal,
  ) {}

  async create(input: CreateAssessment): Promise<Assessment> {
    const body = {
      type: input.type,
      scaleVersionId: input.scaleVersionId,
      reason: validatedReason(input.reason, "评估"),
    };
    const csrfToken = await verifyScope(this.scope, this.identity, this.signal);
    const attempt = JSON.stringify(body);
    return this.submit(attempt, (operationId) =>
      createAssessment(this.scope, body, { csrfToken, operationId }, this.signal),
    );
  }

  private async current(task: Assessment): Promise<AssessmentDetail> {
    if (!sameId(task.childId, this.scope.childId) || !sameId(task.orgId, this.scope.orgId)) {
      throw new PlanError("评估任务与当前儿童或机构不一致。", 403);
    }
    return readAssessment(this.scope, task.assessmentId, this.signal);
  }

  async reopen(task: Assessment): Promise<void> {
    await verifyScope(this.scope, this.identity, this.signal);
    const detail = await this.current(task);
    if (!detail.scaleAvailable) throw unavailable();
    if (detail.assessment.revision !== task.revision || detail.assessment.status !== "in_progress")
      throw changed();
  }

  async change(task: Assessment, action: TransitionAction, input = ""): Promise<Assessment> {
    const expectedRevision = task.revision;
    const body: Transition =
      action === "cancel"
        ? { action, reason: validatedReason(input, "取消"), expectedRevision }
        : { action, expectedRevision };
    const attempt = JSON.stringify([task.assessmentId, body]);
    const csrfToken = await verifyScope(this.scope, this.identity, this.signal);
    const detail = await this.current(task);
    if ((action === "start" || action === "resume") && !detail.scaleAvailable) throw unavailable();
    if (!this.pending.has(attempt)) {
      if (detail.assessment.revision !== expectedRevision) throw changed();
      if (!canChange(detail, action)) {
        throw new PlanError("当前评估状态无法执行此操作。", 409, "STATE_TRANSITION_INVALID");
      }
    }
    return this.submit(attempt, (operationId) =>
      transitionAssessment(task, body, { csrfToken, operationId }, this.signal),
    );
  }

  private async submit(
    attempt: string,
    send: (operationId: string) => Promise<Assessment>,
  ): Promise<Assessment> {
    this.signal.throwIfAborted();
    const operationId = this.pending.get(attempt) ?? crypto.randomUUID();
    this.pending.set(attempt, operationId);
    try {
      const assessment = await send(operationId);
      this.pending.delete(attempt);
      return assessment;
    } catch (error) {
      if (stateConflict(error)) this.pending.delete(attempt);
      throw error;
    }
  }
}
