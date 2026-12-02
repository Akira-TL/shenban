import { restoreSession } from "../account/api.ts";
import { isGrantReadMeta, isGrantWriteMeta } from "../grants/api/metadata.ts";
import { writeHeaders } from "../grants/api/input.ts";
import { MemberInvitationError, memberInvitationRequest } from "../member-invitations/http.ts";
import { isObject, isPositiveInteger, isUuid } from "../member-invitations/primitives.ts";
import type { ConfirmationReceipt, Draft } from "../state.ts";

export interface ConfirmationContext {
  readonly childId: string;
  readonly sessionId: string;
}

type ExpressionSource = "text" | "phrase" | "audio";

interface ExpressionView {
  readonly sessionId: string;
  readonly childId: string;
  readonly sceneId: string;
  readonly createdBy: string;
  readonly source: ExpressionSource;
  readonly revision: number;
  readonly status: "awaiting_confirmation" | "confirmed";
  readonly confirmedText: string | null;
  readonly confirmedRevision: number | null;
  readonly sourceText: string | null;
}

interface CreatedOperation {
  readonly operationId: string;
  readonly childId: string;
  readonly result: ExpressionView;
}

type Field = keyof ExpressionView | keyof CreatedOperation | keyof ConfirmationReceipt;

function fields(value: unknown): value is Partial<Readonly<Record<Field, unknown>>> {
  return isObject(value);
}

function expression(value: unknown): value is ExpressionView {
  return (
    fields(value) &&
    isUuid(value.sessionId) &&
    isUuid(value.childId) &&
    isUuid(value.sceneId) &&
    isUuid(value.createdBy) &&
    (value.source === "text" || value.source === "phrase" || value.source === "audio") &&
    isPositiveInteger(value.revision) &&
    (value.sourceText === null || typeof value.sourceText === "string") &&
    ((value.status === "awaiting_confirmation" &&
      value.confirmedText === null &&
      value.confirmedRevision === null) ||
      (value.status === "confirmed" &&
        typeof value.confirmedText === "string" &&
        value.confirmedText.length > 0 &&
        value.confirmedRevision === value.revision))
  );
}

function operation(value: unknown): value is CreatedOperation {
  return (
    fields(value) && isUuid(value.operationId) && isUuid(value.childId) && expression(value.result)
  );
}

function receipt(value: unknown): value is ConfirmationReceipt {
  return (
    fields(value) &&
    isUuid(value.recordId) &&
    isPositiveInteger(value.confirmedRevision) &&
    typeof value.textHash === "string" &&
    /^[0-9a-f]{64}$/.test(value.textHash)
  );
}

interface Creation {
  readonly key: string;
  readonly sceneId: string;
  readonly text: string;
  readonly result: ExpressionView | null;
}

interface Confirmation {
  readonly key: string;
  readonly sessionId: string;
  readonly revision: number;
  readonly text: string;
  readonly candidateId: string | null;
}

interface ExpectedExpression {
  readonly childId: string;
  readonly sceneId: string;
  readonly actorId: string;
  readonly source: ExpressionSource;
}

export interface VerifiedConfirmation {
  readonly expressionSessionId: string;
  readonly text: string;
  readonly receipt: ConfirmationReceipt;
}

export class ConfirmationError extends Error {
  constructor(
    message: string,
    readonly conflict = false,
  ) {
    super(message);
  }
}

function stale(): ConfirmationError {
  return new ConfirmationError("服务器上的表达版本已变化。请核对最新版本，选择后再确认。", true);
}

export function confirmationError(error: unknown): ConfirmationError {
  if (error instanceof ConfirmationError) return error;
  if (error instanceof MemberInvitationError) {
    if (error.status === 409) return stale();
    if (error.status === 401 || error.status === 403 || error.status === 404)
      return new ConfirmationError("当前会话或表达无法访问，请重新核验儿童工作区。");
    if (error.status === 422) return new ConfirmationError("请检查文字长度和候选后再确认。");
  }
  return new ConfirmationError("还未核对到确认结果。可以使用相同文字重试。");
}

export function normalizeExpression(value: string): string {
  return value
    .replace(/^[\p{White_Space}\u001c-\u001f]+|[\p{White_Space}\u001c-\u001f]+$/gu, "")
    .normalize("NFC");
}

function validatedText(input: string): string {
  const text = normalizeExpression(input);
  if (!text) throw new ConfirmationError("请先写下要表达的文字。");
  if ([...text].length > 500) throw new ConfirmationError("表达最多可写 500 个字。");
  return text;
}

async function identity(context: ConfirmationContext, signal: AbortSignal) {
  const current = await restoreSession(AbortSignal.any([signal, AbortSignal.timeout(8000)]));
  signal.throwIfAborted();
  if (current.meta.sessionId !== context.sessionId)
    throw new ConfirmationError("当前账号会话已变化，请返回后重新打开儿童工作区。");
  return current;
}

function bind(value: ExpressionView, expected: ExpectedExpression, id?: string): ExpressionView {
  if (
    (id && value.sessionId !== id) ||
    value.childId !== expected.childId ||
    value.createdBy !== expected.actorId ||
    value.sceneId !== expected.sceneId ||
    value.source !== expected.source
  )
    throw new ConfirmationError("无法将这条表达核对到当前儿童和来源。");
  return value;
}

function expectedFor(
  draft: Draft,
  context: ConfirmationContext,
  actorId: string,
): ExpectedExpression {
  if (!isUuid(draft.sceneId) || draft.source === "example")
    throw new ConfirmationError("请先选择当前儿童的交流场景，再确认表达。");
  return {
    childId: context.childId,
    sceneId: draft.sceneId,
    actorId,
    source: draft.source === "typed" ? "text" : draft.source === "recognition" ? "audio" : "phrase",
  };
}

async function loadExpression(id: string, expected: ExpectedExpression, signal: AbortSignal) {
  if (!isUuid(id)) throw new ConfirmationError("这条表达的标识无法核对。");
  const reply = await memberInvitationRequest(
    "/children/" + expected.childId + "/expression-sessions/" + id,
    expression,
    new Headers(),
    signal,
    undefined,
    { metaGuard: isGrantReadMeta },
  );
  if (reply.meta.revision !== reply.data.revision)
    throw new ConfirmationError("无法核对当前表达版本。");
  return bind(reply.data, expected, id);
}

export class ConfirmationWorkspace {
  private creation: Creation | null = null;
  private pending: Confirmation | null = null;

  clear(): void {
    this.creation = null;
    this.pending = null;
  }

  private async create(
    expected: ExpectedExpression,
    original: string,
    csrf: string,
    signal: AbortSignal,
  ) {
    const previous = this.creation;
    if (previous && (previous.sceneId !== expected.sceneId || previous.text !== original)) {
      throw new ConfirmationError("请先查清原文字提交的结果，或另开一条表达。");
    }
    const pending = previous ?? {
      key: crypto.randomUUID(),
      sceneId: expected.sceneId,
      text: original,
      result: null,
    };
    if (pending.result) return bind(pending.result, expected);
    this.creation = pending;
    let result: ExpressionView | null = null;
    if (previous) {
      try {
        const prior = await memberInvitationRequest(
          "/children/" + expected.childId + "/expression-session-operations/" + pending.key,
          operation,
          new Headers(),
          signal,
          undefined,
          { metaGuard: isGrantWriteMeta },
        );
        if (
          prior.data.operationId !== pending.key ||
          prior.meta.operationId !== pending.key ||
          prior.data.childId !== expected.childId ||
          prior.meta.revision !== 1
        )
          throw new ConfirmationError("文字原提交的回执无法核对。");
        result = prior.data.result;
      } catch (error: unknown) {
        if (!(error instanceof MemberInvitationError) || error.status !== 404) throw error;
      }
    }
    if (!result) {
      const created = await memberInvitationRequest(
        "/children/" + expected.childId + "/expression-sessions",
        expression,
        writeHeaders(pending.key, csrf),
        signal,
        { source: "text", sceneId: expected.sceneId, text: original },
        { metaGuard: isGrantWriteMeta },
      );
      if (created.meta.revision !== 1 || created.meta.operationId !== pending.key)
        throw new ConfirmationError("文字提交的回执无法核对。");
      result = created.data;
    }
    signal.throwIfAborted();
    bind(result, expected);
    if (
      result.revision !== 1 ||
      result.status !== "awaiting_confirmation" ||
      result.sourceText !== original
    )
      throw new ConfirmationError("这次待确认表达与原文字不一致。");
    this.creation = { ...pending, result };
    return result;
  }

  async submit(
    draft: Draft,
    value: string,
    context: ConfirmationContext,
    signal: AbortSignal,
    candidateId: string | null = null,
  ): Promise<VerifiedConfirmation> {
    const text = validatedText(value);
    const user = await identity(context, signal);
    const expected = expectedFor(draft, context, user.data.userId);
    let id = draft.expressionSessionId;
    let revision = draft.expressionRevision;
    if (!id && expected.source === "text") {
      const created = await this.create(
        expected,
        validatedText(draft.originalText ?? this.creation?.text ?? text),
        user.meta.csrfToken,
        signal,
      );
      id = created.sessionId;
      revision = created.revision;
    }
    if (!isUuid(id) || !isPositiveInteger(revision))
      throw new ConfirmationError("缺少这条待确认表达的实际版本，请重新打开。");
    const old = this.pending;
    const same =
      old &&
      old.sessionId === id &&
      old.revision === revision &&
      old.text === text &&
      old.candidateId === candidateId;
    if (same) {
      const current = await loadExpression(id, expected, signal);
      if (
        current.revision !== revision &&
        (current.revision !== revision + 1 || current.confirmedText !== text)
      )
        throw stale();
    }
    const key = same ? old.key : crypto.randomUUID();
    this.pending = { key, sessionId: id, revision, text, candidateId };
    const saved = await memberInvitationRequest(
      "/expression-sessions/" + id + "/confirm",
      receipt,
      writeHeaders(key, user.meta.csrfToken),
      signal,
      {
        confirmedText: text,
        expectedRevision: revision,
        ...(candidateId ? { selectedCandidateId: candidateId } : {}),
      },
      { expectedStatus: 200, metaGuard: isGrantWriteMeta },
    );
    if (
      saved.meta.operationId !== key ||
      saved.meta.revision !== saved.data.confirmedRevision ||
      saved.data.confirmedRevision !== revision + 1
    )
      throw new ConfirmationError("确认回执未能与本次提交对应，请核对原结果。");
    const actual = await loadExpression(id, expected, signal);
    await identity(context, signal);
    if (
      actual.status !== "confirmed" ||
      actual.revision !== saved.data.confirmedRevision ||
      actual.confirmedText !== text
    )
      throw stale();
    return { expressionSessionId: actual.sessionId, text, receipt: saved.data };
  }

  async reload(draft: Draft, context: ConfirmationContext, signal: AbortSignal): Promise<Draft> {
    const user = await identity(context, signal);
    const expected = expectedFor(draft, context, user.data.userId);
    const id = draft.expressionSessionId ?? this.creation?.result?.sessionId;
    if (!id) throw new ConfirmationError("待确认表达尚未取得标识。");
    const actual = await loadExpression(id, expected, signal);
    await identity(context, signal);
    return {
      ...draft,
      text: actual.confirmedText ?? draft.text,
      expressionSessionId: actual.sessionId,
      expressionRevision: actual.revision,
    };
  }
}
