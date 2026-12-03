import { readChildMode } from "../child-workspace/session.ts";
import { isObject, isUuid } from "../member-invitations/primitives.ts";
import type { ExpressionCandidate } from "../state.ts";

export interface AudioSource {
  readonly childId: string;
  readonly recordingId: string;
  readonly sceneId: string;
}

type ExpressionStatus =
  "submitted" | "recognizing" | "awaiting_confirmation" | "failed" | "cancelled";
type JobStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";

export interface AudioExpression {
  readonly id: string;
  readonly status: ExpressionStatus;
  readonly revision: number;
  readonly job: string | null;
  readonly text: string | null;
  readonly candidates: readonly ExpressionCandidate[];
}

export interface InferenceJob {
  readonly id: string;
  readonly sessionId: string;
  readonly status: JobStatus;
  readonly revision: number;
  readonly resultRevision: number | null;
  readonly error: string | null;
}

type Field =
  | "data"
  | "meta"
  | "requestId"
  | "operationId"
  | "result"
  | "childId"
  | "sceneId"
  | "recordingId"
  | "sessionId"
  | "source"
  | "status"
  | "revision"
  | "jobId"
  | "parentJobId"
  | "inferenceJobId"
  | "resultRef"
  | "resultRevision"
  | "rawText"
  | "candidates"
  | "candidateIds"
  | "confirmedText"
  | "confirmedRevision"
  | "modelVersion"
  | "kind"
  | "errorCode";

function fields(value: unknown): value is Partial<Readonly<Record<Field, unknown>>> {
  return isObject(value);
}

function version(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0;
}

export class InferenceError extends Error {
  constructor(
    message: string,
    readonly status = 0,
  ) {
    super(message);
  }
}

function invalid(): InferenceError {
  return new InferenceError("无法核对当前录音的识别结果。");
}

function candidateChoices(value: unknown, identifiers: unknown): readonly ExpressionCandidate[] {
  if (!Array.isArray(value) || !Array.isArray(identifiers) || value.length !== identifiers.length) {
    throw invalid();
  }
  const seen = new Set<string>();
  return value.map((text: unknown, index) => {
    const candidateId: unknown = identifiers[index];
    if (!isUuid(candidateId) || typeof text !== "string" || !text.trim() || seen.has(candidateId)) {
      throw invalid();
    }
    seen.add(candidateId);
    return { candidateId, text };
  });
}

export class RecognitionApi {
  private session: string | null = null;
  private csrf = "";

  constructor(readonly source: AudioSource) {
    if (!isUuid(source.childId) || !isUuid(source.sceneId) || !isUuid(source.recordingId))
      throw invalid();
  }

  async check(signal: AbortSignal): Promise<void> {
    const reply = await readChildMode(AbortSignal.any([signal, AbortSignal.timeout(8000)]));
    if (
      signal.aborted ||
      reply.data?.childId !== this.source.childId ||
      (this.session !== null && reply.meta.sessionId !== this.session)
    )
      throw new InferenceError("当前儿童或会话已变化，请重新打开儿童模式。", 403);
    this.session = reply.meta.sessionId;
    this.csrf = reply.meta.csrfToken;
  }

  private async request(
    path: string,
    signal: AbortSignal,
    code = 200,
    write?: { readonly key: string; readonly body: string },
  ): Promise<unknown> {
    const headers = new Headers({ Accept: "application/json" });
    if (write) {
      headers.set("Content-Type", "application/json");
      headers.set("Idempotency-Key", write.key);
      headers.set("X-CSRF-Token", this.csrf);
    }
    let response: Response;
    try {
      response = await fetch("/api/v1" + path, {
        method: write ? "POST" : "GET",
        headers,
        body: write?.body,
        signal: AbortSignal.any([signal, AbortSignal.timeout(8000)]),
        credentials: "same-origin",
        redirect: "error",
        cache: "no-store",
      });
    } catch {
      throw new InferenceError("连接中断或等待超时，请核对原操作。");
    }
    if (response.status !== code) {
      const detail =
        response.status === 401 || response.status === 403
          ? "当前儿童会话已失效，请重新核验。"
          : response.status === 409
            ? "表达状态已变化，请先查询原结果。"
            : "暂时无法读取这次识别，请稍后重试。";
      throw new InferenceError(detail, response.status);
    }
    const body: unknown = await response.json().catch(() => null);
    if (
      !response.headers.get("Content-Type")?.startsWith("application/json") ||
      !fields(body) ||
      !fields(body.meta) ||
      !isUuid(body.meta.requestId) ||
      response.headers.get("X-Request-ID") !== body.meta.requestId ||
      (write && body.meta.operationId !== write.key)
    )
      throw invalid();
    return body.data;
  }

  private expression(data: unknown, expected?: string): AudioExpression {
    if (
      !fields(data) ||
      !isUuid(data.sessionId) ||
      (expected && data.sessionId !== expected) ||
      data.childId !== this.source.childId ||
      data.recordingId !== this.source.recordingId ||
      data.sceneId !== this.source.sceneId ||
      data.source !== "audio" ||
      !version(data.revision) ||
      (data.inferenceJobId !== null && !isUuid(data.inferenceJobId)) ||
      data.confirmedText !== null ||
      data.confirmedRevision !== null
    )
      throw invalid();
    const { status, rawText } = data;
    if (
      status !== "submitted" &&
      status !== "recognizing" &&
      status !== "awaiting_confirmation" &&
      status !== "failed" &&
      status !== "cancelled"
    )
      throw invalid();
    if (
      (status === "failed" || status === "recognizing" || status === "awaiting_confirmation") &&
      data.inferenceJobId === null
    )
      throw invalid();
    if (
      status === "awaiting_confirmation" &&
      (typeof rawText !== "string" ||
        !rawText.trim() ||
        typeof data.modelVersion !== "string" ||
        !Array.isArray(data.candidates) ||
        data.candidates[0] !== rawText)
    )
      throw invalid();
    return {
      id: data.sessionId,
      status,
      revision: data.revision,
      job: data.inferenceJobId,
      text: status === "awaiting_confirmation" && typeof rawText === "string" ? rawText : null,
      candidates:
        status === "awaiting_confirmation"
          ? candidateChoices(data.candidates, data.candidateIds)
          : [],
    };
  }

  private job(data: unknown, expected: string | null, sessionId: string): InferenceJob {
    if (
      !fields(data) ||
      !isUuid(data.jobId) ||
      (expected && data.jobId !== expected) ||
      data.sessionId !== sessionId ||
      data.childId !== this.source.childId ||
      data.kind !== "expression_recognition" ||
      !version(data.revision)
    )
      throw invalid();
    const status = data.status;
    if (
      status !== "queued" &&
      status !== "running" &&
      status !== "succeeded" &&
      status !== "failed" &&
      status !== "cancelled"
    )
      throw invalid();
    if (status === "succeeded" && (data.resultRef !== sessionId || !version(data.resultRevision)))
      throw invalid();
    return {
      id: data.jobId,
      sessionId,
      status,
      revision: data.revision,
      resultRevision:
        status === "succeeded" && version(data.resultRevision) ? data.resultRevision : null,
      error: status === "failed" && typeof data.errorCode === "string" ? data.errorCode : null,
    };
  }

  async recover(key: string, signal: AbortSignal): Promise<AudioExpression | null> {
    try {
      const data = await this.request(
        "/children/" + this.source.childId + "/expression-session-operations/" + key,
        signal,
      );
      if (!fields(data) || data.operationId !== key || data.childId !== this.source.childId)
        throw invalid();
      return this.expression(data.result);
    } catch (error) {
      if (error instanceof InferenceError && error.status === 404) return null;
      throw error;
    }
  }

  async create(key: string, signal: AbortSignal): Promise<AudioExpression> {
    const { childId, recordingId, sceneId } = this.source;
    return this.expression(
      await this.request("/children/" + childId + "/expression-sessions", signal, 201, {
        key,
        body: JSON.stringify({ source: "audio", recordingId, sceneId }),
      }),
    );
  }

  async read(id: string, signal: AbortSignal): Promise<AudioExpression> {
    return this.expression(
      await this.request("/children/" + this.source.childId + "/expression-sessions/" + id, signal),
      id,
    );
  }

  async start(expression: AudioExpression, key: string, signal: AbortSignal): Promise<string> {
    const data = await this.request(
      "/expression-sessions/" + expression.id + "/recognize",
      signal,
      202,
      {
        key,
        body: JSON.stringify({ expectedRevision: expression.revision }),
      },
    );
    if (!fields(data) || !isUuid(data.inferenceJobId)) throw invalid();
    return data.inferenceJobId;
  }

  async readJob(id: string, sessionId: string, signal: AbortSignal): Promise<InferenceJob> {
    return this.job(await this.request("/jobs/" + id, signal), id, sessionId);
  }

  async retry(job: InferenceJob, key: string, signal: AbortSignal): Promise<InferenceJob> {
    const value = await this.request("/jobs/" + job.id + "/retry", signal, 202, {
      key,
      body: JSON.stringify({ expectedRevision: job.revision }),
    });
    if (!fields(value) || value.parentJobId !== job.id) throw invalid();
    const result = this.job(value, null, job.sessionId);
    if (result.id === job.id) throw invalid();
    return result;
  }

  async cancel(expression: AudioExpression, key: string, signal: AbortSignal): Promise<void> {
    const value = this.expression(
      await this.request("/expression-sessions/" + expression.id + "/cancel", signal, 200, {
        key,
        body: JSON.stringify({ expectedRevision: expression.revision }),
      }),
      expression.id,
    );
    if (value.status !== "cancelled") throw invalid();
  }
}
