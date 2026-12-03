import { DeviceApi } from "../devices/api.ts";
import { object } from "../devices/contracts.ts";
import type { Binding, Connection } from "../devices/contracts.ts";
import { writeHeaders } from "../grants/api/input.ts";
import { isGrantReadMeta, isGrantWriteMeta } from "../grants/api/metadata.ts";
import { isPositiveInteger, isUuid } from "../grants/api/primitives.ts";
import { memberInvitationRequest } from "../member-invitations/http.ts";
import type { PlaybackBinding, PlaybackStatus } from "./api.ts";

export type DeviceAction = "start" | "pause" | "resume" | "stop";
type Delivery =
  | "reserved"
  | "preparing"
  | "awaiting_receipt"
  | "confirmed"
  | "unknown"
  | "unavailable"
  | "cancelled";
type CommandState =
  "queued" | "working" | "sent" | "confirmed" | "unknown" | "rejected" | "cancelled";

export interface DeviceCommand {
  readonly commandId: string;
  readonly action: DeviceAction;
  readonly expectedRevision: number;
}

export interface DevicePlayback {
  readonly playbackId: string;
  readonly childId: string;
  readonly sessionId: string;
  readonly confirmedRevision: number;
  readonly voiceId: string;
  readonly voiceVersionId: string;
  readonly target: "device";
  readonly deviceId: string;
  readonly status: PlaybackStatus | "requested";
  readonly revision: number;
  readonly positionMs: number;
  readonly durationMs: number | null;
  readonly connection: Connection;
  readonly delivery: Delivery;
  readonly commandId: string | null;
  readonly commandAction: DeviceAction | null;
  readonly commandState: CommandState | null;
}

function nonnegative(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function playback(value: unknown): value is DevicePlayback {
  return (
    object(value) &&
    value.target === "device" &&
    [
      value.playbackId,
      value.childId,
      value.sessionId,
      value.voiceId,
      value.voiceVersionId,
      value.deviceId,
    ].every(isUuid) &&
    [value.confirmedRevision, value.revision].every(isPositiveInteger) &&
    nonnegative(value.positionMs) &&
    (value.durationMs === null ||
      (isPositiveInteger(value.durationMs) && value.positionMs <= value.durationMs)) &&
    (value.connection === "connected" ||
      value.connection === "disconnected" ||
      value.connection === "unknown") &&
    ["requested", "playing", "paused", "ended", "stopped", "failed"].some(
      (status) => status === value.status,
    ) &&
    [
      "reserved",
      "preparing",
      "awaiting_receipt",
      "confirmed",
      "unknown",
      "unavailable",
      "cancelled",
    ].some((status) => status === value.delivery) &&
    (value.commandId === null || isUuid(value.commandId)) &&
    (value.commandAction === null ||
      ["start", "pause", "resume", "stop"].some((action) => action === value.commandAction)) &&
    (value.commandState === null ||
      ["queued", "working", "sent", "confirmed", "unknown", "rejected", "cancelled"].some(
        (state) => state === value.commandState,
      ))
  );
}

function matches(data: DevicePlayback, binding: PlaybackBinding, device: string): boolean {
  return (
    data.childId === binding.childId &&
    data.sessionId === binding.expressionId &&
    data.confirmedRevision === binding.confirmedRevision &&
    data.voiceId === binding.preset.voiceId &&
    data.voiceVersionId === binding.preset.versionId &&
    data.deviceId === device
  );
}

export async function playbackDevices(child: string, signal: AbortSignal): Promise<Binding[]> {
  const workspace = await new DeviceApi("", signal).workspace(child);
  if (workspace.childId !== child) throw new Error("设备与当前儿童不一致。");
  return workspace.configured
    ? workspace.bindings.filter(
        (item) => item.status === "bound" && item.capabilities.playback && item.childId === child,
      )
    : [];
}

export async function requestDevice(
  binding: PlaybackBinding,
  device: string,
  key: string,
  csrf: string,
  signal: AbortSignal,
): Promise<DevicePlayback> {
  const reply = await memberInvitationRequest(
    `/expression-sessions/${binding.expressionId}/playbacks`,
    playback,
    writeHeaders(key, csrf),
    signal,
    {
      target: "device",
      deviceId: device,
      confirmedRevision: binding.confirmedRevision,
      voiceId: binding.preset.voiceId,
      voiceVersion: binding.preset.versionId,
    },
    { expectedStatus: 202, metaGuard: isGrantWriteMeta },
  );
  if (
    reply.meta.operationId !== key ||
    reply.meta.revision !== reply.data.revision ||
    !matches(reply.data, binding, device)
  )
    throw new Error("设备播报申请的回执无法核对。");
  return reply.data;
}

const commandPath = (id: string) => `/playbacks/${id}/device-commands`;

export async function sendDeviceCommand(
  attempt: DevicePlayback,
  binding: PlaybackBinding,
  command: DeviceCommand,
  csrf: string,
  signal: AbortSignal,
) {
  const reply = await memberInvitationRequest(
    commandPath(attempt.playbackId),
    playback,
    writeHeaders(command.commandId, csrf),
    signal,
    command,
    { expectedStatus: 202, metaGuard: isGrantWriteMeta },
  );
  if (
    reply.meta.operationId !== command.commandId ||
    reply.meta.revision !== reply.data.revision ||
    reply.data.playbackId !== attempt.playbackId ||
    !matches(reply.data, binding, attempt.deviceId)
  )
    throw new Error("设备控制回执无法核对。");
  return reply.data;
}

export async function readDevicePlayback(
  attempt: DevicePlayback,
  binding: PlaybackBinding,
  signal: AbortSignal,
) {
  const reply = await memberInvitationRequest(
    `/playbacks/${attempt.playbackId}/device-status`,
    playback,
    new Headers(),
    signal,
    undefined,
    { metaGuard: isGrantReadMeta },
  );
  if (
    reply.meta.revision !== reply.data.revision ||
    reply.data.playbackId !== attempt.playbackId ||
    !matches(reply.data, binding, attempt.deviceId)
  )
    throw new Error("设备播报结果与当前确认内容无法核对。");
  return reply.data;
}

export function dismissDevicePlayback(attempt: DevicePlayback, csrf: string): void {
  const command: DeviceCommand = {
    commandId: crypto.randomUUID(),
    action: "stop",
    expectedRevision: attempt.revision,
  };
  void fetch(`/api/v1${commandPath(attempt.playbackId)}`, {
    method: "POST",
    credentials: "same-origin",
    mode: "same-origin",
    redirect: "error",
    cache: "no-store",
    keepalive: true,
    headers: writeHeaders(command.commandId, csrf),
    body: JSON.stringify(command),
  }).catch(() => {});
}
