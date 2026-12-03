import { AccountError, restoreSession } from "../../account/api.ts";
import { sameId } from "../../grants/api/primitives.ts";
import {
  readAssessmentRecordingContext,
  uploadDurationLimit,
} from "../../recording-upload/client.ts";
import { RecordingError } from "../../recording-upload/contracts.ts";
import type { AssessmentRecordingScope } from "../../recording-upload/contracts.ts";

export async function authorizeRecording(
  assessment: AssessmentRecordingScope["assessment"],
  childId: string,
  signal: AbortSignal,
  original?: AssessmentRecordingScope,
): Promise<AssessmentRecordingScope> {
  const request = AbortSignal.any([signal, AbortSignal.timeout(15_000)]);
  const sessionId = original?.sessionId ?? (await restoreSession(request)).meta.sessionId;
  const { data: context, meta } = await readAssessmentRecordingContext(
    assessment,
    childId,
    request,
  );
  if (!context.available || context.fixtureOnly) {
    throw new RecordingError(context.reason ?? "当前评估没有麦克风采集许可。", 403);
  }
  if (uploadDurationLimit(context) < context.minDurationMs) {
    throw new RecordingError("当前录音的时长与大小限制不一致。", 422);
  }
  const { data: identity, meta: session } = await restoreSession(request);
  request.throwIfAborted();
  if (
    identity.status !== "active" ||
    !sameId(session.sessionId, sessionId) ||
    Date.parse(session.sessionExpiresAt) <=
      Math.max(Date.parse(session.serverTime), Date.parse(meta.serverTime))
  ) {
    throw new RecordingError("评估会话已变化或到期，请重新进入任务。", 401);
  }
  const prior = original?.context;
  if (
    prior &&
    (!sameId(prior.consentId, context.consentId) ||
      prior.maxBytes !== context.maxBytes ||
      prior.minDurationMs !== context.minDurationMs ||
      prior.maxDurationMs !== context.maxDurationMs)
  ) {
    throw new RecordingError("录音许可或采集限制已变化，请重新录音。", 403);
  }
  return { childId, assessment, context, sessionId, csrf: session.csrfToken };
}

export function terminalRecordingError(error: unknown): boolean {
  return (
    (error instanceof RecordingError || error instanceof AccountError) &&
    [401, 403, 404, 409, 410, 413, 415, 422].includes(error.status)
  );
}

export function recordingMessage(error: unknown, fallback: string): string {
  if (error instanceof RecordingError && error.status === 401) {
    return "会话已失效，请重新进入评估任务。";
  }
  return error instanceof RecordingError || error instanceof AccountError
    ? error.message
    : fallback;
}

export async function waitForAudio(ms: number, signal: AbortSignal): Promise<void> {
  signal.throwIfAborted();
  await new Promise<void>((resolve) => {
    const done = () => {
      clearTimeout(timer);
      signal.removeEventListener("abort", done);
      resolve();
    };
    const timer = setTimeout(done, ms);
    signal.addEventListener("abort", done, { once: true });
  });
  signal.throwIfAborted();
}

export async function watchAudioAccess(
  signal: AbortSignal,
  check: (request: AbortSignal) => Promise<unknown>,
  interrupted: (error: unknown) => void,
): Promise<void> {
  try {
    while (!signal.aborted) {
      await waitForAudio(2000, signal);
      await check(AbortSignal.any([signal, AbortSignal.timeout(3000)]));
    }
  } catch (error) {
    if (!signal.aborted) interrupted(error);
  }
}
