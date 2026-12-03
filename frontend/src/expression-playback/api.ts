import { restoreSession } from "../account/api.ts";
import type { ConfirmationContext } from "../expression-confirmation/workspace.ts";
import { grantErrorDetails } from "../grants/api/errors.ts";
import { writeHeaders } from "../grants/api/input.ts";
import { isEmptyGrantMeta, isGrantWriteMeta } from "../grants/api/metadata.ts";
import { MemberInvitationError, memberInvitationRequest } from "../member-invitations/http.ts";
import { isObject, isPositiveInteger, isUuid } from "../member-invitations/primitives.ts";
import { findStandardPreset, isPresetKey, type PresetKey } from "../personal-voice/presets.ts";

export type PlaybackEventType = "started" | "paused" | "resumed" | "ended" | "stopped" | "failed";
export type PlaybackStatus = "playing" | "paused" | "ended" | "stopped" | "failed";

export interface Preset {
  readonly voiceId: string;
  readonly versionId: string;
  readonly label: string;
  readonly kind: "preset";
  readonly presetKey?: PresetKey;
  readonly status: "ready" | "unavailable";
  readonly enabled: boolean;
}

export type PlaybackVoice = Pick<Preset, "voiceId" | "versionId" | "label" | "presetKey"> & {
  readonly kind: "preset" | "personal";
};

interface Directory {
  readonly voices: readonly Preset[];
  readonly selectedVoiceId: string | null;
}

export interface PlaybackReceipt {
  readonly playbackId: string;
  readonly status: "requested";
  readonly audioUrl: string;
}

export interface PlaybackEvent {
  readonly eventId: string;
  readonly type: PlaybackEventType;
  readonly positionMs: number;
}

interface PlaybackEventResult {
  readonly playbackId: string;
  readonly childId: string;
  readonly sessionId: string;
  readonly confirmedRevision: number;
  readonly voiceId: string;
  readonly voiceVersionId: string;
  readonly target: "phone";
  readonly status: PlaybackStatus;
  readonly revision: number;
  readonly positionMs: number;
}

type Field = keyof Preset | keyof Directory | keyof PlaybackReceipt | keyof PlaybackEventResult;

const statuses: Record<PlaybackEventType, PlaybackStatus> = {
  started: "playing",
  paused: "paused",
  resumed: "playing",
  ended: "ended",
  stopped: "stopped",
  failed: "failed",
};

function fields(value: unknown): value is Partial<Readonly<Record<Field, unknown>>> {
  return isObject(value);
}

function preset(value: unknown): value is Preset {
  return (
    fields(value) &&
    isUuid(value.voiceId) &&
    isUuid(value.versionId) &&
    value.kind === "preset" &&
    (value.presetKey === undefined || isPresetKey(value.presetKey)) &&
    typeof value.label === "string" &&
    value.label.length > 0 &&
    ((value.status === "ready" && value.enabled === true) ||
      (value.status === "unavailable" && value.enabled === false))
  );
}

function directory(value: unknown): value is Directory {
  return (
    fields(value) &&
    (value.selectedVoiceId === null || isUuid(value.selectedVoiceId)) &&
    Array.isArray(value.voices) &&
    value.voices.every(preset)
  );
}

function receipt(value: unknown): value is PlaybackReceipt {
  return (
    fields(value) &&
    isUuid(value.playbackId) &&
    value.status === "requested" &&
    value.audioUrl === "/api/v1/playbacks/" + value.playbackId + "/audio"
  );
}

function eventReply(value: unknown): value is PlaybackEventResult {
  return (
    fields(value) &&
    isUuid(value.playbackId) &&
    isUuid(value.childId) &&
    isUuid(value.sessionId) &&
    isUuid(value.voiceId) &&
    isUuid(value.voiceVersionId) &&
    isPositiveInteger(value.confirmedRevision) &&
    isPositiveInteger(value.revision) &&
    value.target === "phone" &&
    typeof value.positionMs === "number" &&
    Number.isSafeInteger(value.positionMs) &&
    value.positionMs >= 0 &&
    (value.status === "playing" ||
      value.status === "paused" ||
      value.status === "ended" ||
      value.status === "stopped" ||
      value.status === "failed")
  );
}

export async function playbackIdentity(context: ConfirmationContext, signal: AbortSignal) {
  const account = await restoreSession(AbortSignal.any([signal, AbortSignal.timeout(8000)]));
  signal.throwIfAborted();
  if (account.meta.sessionId !== context.sessionId) throw new Error("当前儿童会话已变化。");
  return account.meta;
}

export async function playbackStandard(
  context: ConfirmationContext,
  signal: AbortSignal,
): Promise<Preset | null> {
  if (!isUuid(context.childId)) throw new Error("当前儿童无法核对。");
  await playbackIdentity(context, signal);
  const reply = await memberInvitationRequest(
    "/children/" + context.childId + "/voices?includePersonal=false",
    directory,
    new Headers(),
    signal,
    undefined,
    { metaGuard: isEmptyGrantMeta },
  );
  const standard = findStandardPreset(reply.data.voices);
  return standard?.enabled ? standard : null;
}

export interface PlaybackBinding {
  readonly childId: string;
  readonly expressionId: string;
  readonly confirmedRevision: number;
  readonly preset: PlaybackVoice;
}

type PlaybackTarget =
  { readonly target: "phone" } | { readonly target: "device"; readonly deviceId: string };

export class PlaybackVoiceUnavailable extends Error {}

const voiceErrors = ["VOICE_NOT_READY", "CONSENT_REVOKED"];

function voiceUnavailable(status: number, code: string | null | undefined): void {
  if (status === 409 && code === "VOICE_NOT_READY")
    throw new PlaybackVoiceUnavailable("当前所选声线不可用。");
  if (status === 403 && code === "CONSENT_REVOKED")
    throw new PlaybackVoiceUnavailable("声线合成用途已失效。");
}

function rethrowPlaybackError(error: unknown): never {
  if (error instanceof MemberInvitationError) voiceUnavailable(error.status, error.details?.code);
  throw error;
}

export async function readVoiceFailure(response: Response, signal: AbortSignal): Promise<void> {
  if (response.status !== 403 && response.status !== 409) return;
  const requestId = response.headers.get("X-Request-ID");
  const contentType = response.headers.get("Content-Type")?.split(";", 1)[0]?.trim().toLowerCase();
  if (!isUuid(requestId) || contentType !== "application/json") return;
  const value: unknown = await response.json().catch(() => null);
  signal.throwIfAborted();
  voiceUnavailable(response.status, grantErrorDetails(value, requestId)?.code);
}

export async function reservePlayback<T>(
  binding: PlaybackBinding,
  target: PlaybackTarget,
  key: string,
  csrf: string,
  signal: AbortSignal,
  guard: (data: unknown) => data is T,
) {
  try {
    const reply = await memberInvitationRequest(
      `/expression-sessions/${binding.expressionId}/playbacks`,
      guard,
      writeHeaders(key, csrf),
      signal,
      {
        ...target,
        confirmedRevision: binding.confirmedRevision,
        voiceId: binding.preset.voiceId,
        voiceVersion: binding.preset.versionId,
      },
      { expectedStatus: 202, metaGuard: isGrantWriteMeta, additionalErrorCodes: voiceErrors },
    );
    if (reply.meta.operationId !== key) throw new Error("播放请求的回执无法核对。");
    return reply;
  } catch (error) {
    return rethrowPlaybackError(error);
  }
}

export async function requestPlayback(
  binding: PlaybackBinding,
  key: string,
  csrf: string,
  signal: AbortSignal,
): Promise<PlaybackReceipt> {
  const reply = await reservePlayback(binding, { target: "phone" }, key, csrf, signal, receipt);
  if (reply.meta.revision !== 1) throw new Error("播放请求的回执无法核对。");
  return reply.data;
}

export async function reportPlayback(
  playbackId: string,
  binding: PlaybackBinding,
  event: PlaybackEvent,
  csrf: string,
  signal: AbortSignal,
): Promise<PlaybackEventResult> {
  const reply = await memberInvitationRequest(
    "/playbacks/" + playbackId + "/events",
    eventReply,
    writeHeaders(event.eventId, csrf),
    signal,
    event,
    { expectedStatus: 200, metaGuard: isGrantWriteMeta, additionalErrorCodes: voiceErrors },
  ).catch(rethrowPlaybackError);
  const value = reply.data;
  if (
    reply.meta.operationId !== event.eventId ||
    reply.meta.revision !== value.revision ||
    value.playbackId !== playbackId ||
    value.childId !== binding.childId ||
    value.sessionId !== binding.expressionId ||
    value.confirmedRevision !== binding.confirmedRevision ||
    value.voiceId !== binding.preset.voiceId ||
    value.voiceVersionId !== binding.preset.versionId ||
    value.status !== statuses[event.type] ||
    value.positionMs !== event.positionMs
  )
    throw new Error("无法核对这次播放的服务器回执。");
  return value;
}
