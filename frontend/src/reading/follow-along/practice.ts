import { sameId } from "../../grants/api/primitives.ts";
import {
  matchesAttempt,
  matchesSession,
  readAttempts,
  readSession,
  startSession,
  writeAttempt,
} from "../../practice/api/sessions.ts";
import type {
  AttemptInput,
  SessionInput,
  TrainingAttempt,
  TrainingSession,
} from "../../practice/api/sessions.ts";
import { boundChild, PracticeError } from "../../practice/api/transport.ts";
import type { ChildBinding } from "../../practice/api/transport.ts";
import { WorkspaceError } from "../../child-workspace/session.ts";

export class FollowAlongPractice {
  private readonly target: SessionInput;
  private sessionId: string | null = null;
  private startKey: string | null = null;

  constructor(
    private readonly child: ChildBinding,
    versionId: string,
    private readonly origin: "real" | "synthetic",
  ) {
    this.target = { childId: child.childId, contentVersionId: versionId, taskInstanceId: null };
  }

  async authorize(signal: AbortSignal) {
    const child = await boundChild(signal, this.child).catch((error: unknown) => {
      if (error instanceof WorkspaceError && error.status === 404)
        throw new PracticeError(error.message, 403);
      throw error;
    });
    if (child.dataOrigin !== this.origin)
      throw new PracticeError("当前儿童无权使用这本绘本的跟读功能。", 403);
    return child;
  }

  async open(csrf: string, signal: AbortSignal) {
    if (this.sessionId) {
      const current = await readSession(this.sessionId, signal);
      signal.throwIfAborted();
      if (!matchesSession(current.data, this.target))
        throw new PracticeError("跟读会话与当前儿童或绘本版本不一致。");
      if (current.data.status === "active") return current;
      this.clear();
    }
    this.startKey ??= crypto.randomUUID();
    const current = await startSession(this.target, csrf, this.startKey, signal);
    signal.throwIfAborted();
    if (current.data.status !== "active") {
      this.clear();
      throw new PracticeError("上次跟读会话已结束，请重新开始录音。", 409);
    }
    this.sessionId = current.data.trainingSessionId;
    return current;
  }

  clear(): void {
    this.sessionId = null;
    this.startKey = null;
  }
}

function checkedAttempt(receipt: TrainingAttempt, body: AttemptInput): TrainingAttempt {
  const originalUnavailable =
    receipt.recordingId === null &&
    receipt.status === "unscored" &&
    receipt.reasons.includes("RECORDING_UNAVAILABLE");
  const evidence = originalUnavailable ? { ...receipt, recordingId: body.recordingId } : receipt;
  if (
    !matchesAttempt(evidence, body) ||
    receipt.activeIntervals.length !== body.activeIntervals.length ||
    !receipt.activeIntervals.every((interval, index) => {
      const sent = body.activeIntervals[index];
      return (
        sent !== undefined && sent.startMs === interval.startMs && sent.endMs === interval.endMs
      );
    })
  )
    throw new PracticeError("跟读回执与原提交不一致，请稍后核对。", 409);
  return receipt;
}

export async function saveFollowAlong(
  training: TrainingSession,
  body: AttemptInput,
  csrf: string,
  recover: boolean,
  signal: AbortSignal,
): Promise<TrainingAttempt> {
  if (recover) {
    const attempts = await readAttempts(training, signal);
    signal.throwIfAborted();
    const receipt = attempts.find((entry) => sameId(entry.attemptId, body.attemptId));
    if (receipt) return checkedAttempt(receipt, body);
  }
  return checkedAttempt(await writeAttempt(training, body, csrf, signal), body);
}
