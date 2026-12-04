import { isTimestamp, isUuid } from "../grants/api/primitives.ts";

export type Platform = "web" | "android" | "ios";
export type Connection = "connected" | "disconnected" | "unknown";
export type Setting = "set_volume" | "noise" | "latency";
export type PhysicalAction = "unbind" | "upgrade" | "recover";

export interface Capabilities {
  volume: { minimum: number; maximum: number; step?: number } | null;
  noise: boolean;
  latency: boolean;
  playback: boolean;
  stopRecording: boolean;
  firmware: boolean;
}

export interface Device {
  deviceId: string;
  name: string;
  identifierSuffix: string;
  modelId: string;
  protocolVersion: string;
  capabilities: Capabilities;
}

export interface Candidate extends Device {
  signalDbm: number | null;
}

export interface Binding extends Device {
  bindingId: string;
  childId: string;
  guardianId: string;
  status: "bound" | "unbinding" | "unbound";
  revision: number;
  pairedAt: string;
}

export interface Workspace {
  childId: string;
  nickname: string;
  configured: boolean;
  guardianControls: boolean;
  networkDiscovery?: boolean;
  platforms: Platform[];
  bindings: Binding[];
}

export interface Scan {
  scanId: string;
  status:
    | "scanning"
    | "complete"
    | "cancelled"
    | "expired"
    | "unknown"
    | "denied"
    | "blocked"
    | "unsupported";
  expiresAt: string;
  candidates: Candidate[];
}

export interface Pairing {
  pairingId: string;
  deviceId: string;
  status: "waiting" | "confirmed" | "cancelled" | "rejected" | "expired" | "unknown" | "bound";
  expiresAt: string;
  physicalConfirmationAt: string | null;
  bindingId: string | null;
}

export interface Operation {
  operationId: string;
  kind: "command" | PhysicalAction;
  status:
    | "queued"
    | "sent"
    | "unknown"
    | "acknowledged"
    | "read_back"
    | "failed"
    | "updating"
    | "verifying"
    | "recovery_required"
    | "succeeded"
    | "recovering"
    | "recovered";
  commandType: Setting | null;
  actualValue: number | boolean | null;
  deviceRevision: number | null;
  ackAt: string | null;
  progress: number | null;
  firmwareVersionId: string | null;
  recoveryInstructions: string | null;
}

export interface Telemetry {
  observedAt: string;
  connection: "connected" | "disconnected";
  deviceRevision: number;
  batteryPercent: number | null;
  signalDbm: number | null;
  volume: number | null;
  noise: boolean | null;
  latency: boolean | null;
  firmwareVersionId: string | null;
}

export interface FirmwareChoice {
  firmwareVersionId: string;
  minimumBatteryPercent: number;
  recoveryInstructions: string;
}

export interface BindingState {
  binding: Binding;
  telemetry: Telemetry | null;
  connection: Connection;
  firmwareChoices: FirmwareChoice[];
  activeOperation: Operation | null;
  latestOperation: Operation | null;
}

export interface ChildChoice {
  childId: string;
  nickname: string;
}
export interface GuardianProof {
  guardianProofRef: string;
  validUntil: string;
}

export function object(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function text(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function boolean(value: unknown): value is boolean {
  return typeof value === "boolean";
}

function integer(value: unknown, min: number, max = Number.MAX_SAFE_INTEGER): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= min && value <= max;
}

function percent(value: unknown): value is number {
  return integer(value, 0, 100);
}
function revision(value: unknown): value is number {
  return integer(value, 1);
}
function signal(value: unknown): value is number {
  return integer(value, -150, 0);
}

function choice<const V extends string>(value: unknown, choices: readonly V[]): value is V {
  return choices.some((item) => item === value);
}

function nullable<T>(check: (value: unknown) => value is T, value: unknown): value is T | null {
  return value === null || check(value);
}

function list<T>(value: unknown, check: (entry: unknown) => entry is T): value is T[] {
  return Array.isArray(value) && value.every(check);
}

export function platform(value: unknown): value is Platform {
  return choice(value, ["android", "ios", "web"]);
}

function capabilities(value: unknown): value is Capabilities {
  if (!object(value)) return false;
  const volume = value.volume;
  return (
    (volume === null ||
      (object(volume) &&
        percent(volume.minimum) &&
        percent(volume.maximum) &&
        volume.minimum <= volume.maximum &&
        (volume.step === undefined || integer(volume.step, 1, 100)))) &&
    boolean(value.noise) &&
    boolean(value.latency) &&
    boolean(value.playback) &&
    boolean(value.stopRecording) &&
    boolean(value.firmware)
  );
}

function device(value: unknown): value is Device {
  return (
    object(value) &&
    isUuid(value.deviceId) &&
    text(value.name) &&
    text(value.modelId) &&
    text(value.identifierSuffix) &&
    text(value.protocolVersion) &&
    capabilities(value.capabilities)
  );
}

export function candidate(value: unknown): value is Candidate {
  return object(value) && nullable(signal, value.signalDbm) && device(value);
}

export function binding(value: unknown): value is Binding {
  return (
    object(value) &&
    isUuid(value.bindingId) &&
    isUuid(value.childId) &&
    isUuid(value.guardianId) &&
    choice(value.status, ["bound", "unbinding", "unbound"]) &&
    revision(value.revision) &&
    isTimestamp(value.pairedAt) &&
    device(value)
  );
}

export function workspace(value: unknown): value is Workspace {
  return (
    object(value) &&
    isUuid(value.childId) &&
    text(value.nickname) &&
    boolean(value.configured) &&
    boolean(value.guardianControls) &&
    (value.networkDiscovery === undefined || boolean(value.networkDiscovery)) &&
    list(value.platforms, platform) &&
    list(value.bindings, binding) &&
    value.bindings.every((item) => item.childId === value.childId)
  );
}

export function scan(value: unknown): value is Scan {
  return (
    object(value) &&
    isUuid(value.scanId) &&
    isTimestamp(value.expiresAt) &&
    list(value.candidates, candidate) &&
    choice(value.status, [
      "scanning",
      "complete",
      "cancelled",
      "expired",
      "unknown",
      "denied",
      "blocked",
      "unsupported",
    ])
  );
}

export function pairing(value: unknown): value is Pairing {
  return (
    object(value) &&
    isUuid(value.pairingId) &&
    isUuid(value.deviceId) &&
    isTimestamp(value.expiresAt) &&
    nullable(isTimestamp, value.physicalConfirmationAt) &&
    nullable(isUuid, value.bindingId) &&
    choice(value.status, [
      "waiting",
      "confirmed",
      "cancelled",
      "rejected",
      "expired",
      "unknown",
      "bound",
    ]) &&
    (value.status !== "confirmed" || value.physicalConfirmationAt !== null) &&
    (value.status !== "bound" || value.bindingId !== null)
  );
}

export function operation(value: unknown): value is Operation {
  return (
    object(value) &&
    isUuid(value.operationId) &&
    choice(value.kind, ["command", "unbind", "upgrade", "recover"]) &&
    choice(value.status, [
      "queued",
      "sent",
      "unknown",
      "acknowledged",
      "read_back",
      "failed",
      "updating",
      "verifying",
      "recovery_required",
      "succeeded",
      "recovering",
      "recovered",
    ]) &&
    (value.commandType === null || choice(value.commandType, ["set_volume", "noise", "latency"])) &&
    (value.actualValue === null ||
      typeof value.actualValue === "boolean" ||
      percent(value.actualValue)) &&
    nullable(revision, value.deviceRevision) &&
    nullable(isTimestamp, value.ackAt) &&
    nullable(percent, value.progress) &&
    nullable(text, value.firmwareVersionId) &&
    nullable(text, value.recoveryInstructions)
  );
}

function telemetry(value: unknown): value is Telemetry {
  return (
    object(value) &&
    isTimestamp(value.observedAt) &&
    choice(value.connection, ["connected", "disconnected"]) &&
    revision(value.deviceRevision) &&
    nullable(percent, value.batteryPercent) &&
    nullable(signal, value.signalDbm) &&
    nullable(percent, value.volume) &&
    nullable(boolean, value.noise) &&
    nullable(boolean, value.latency) &&
    nullable(text, value.firmwareVersionId)
  );
}

function firmware(value: unknown): value is FirmwareChoice {
  return (
    object(value) &&
    text(value.firmwareVersionId) &&
    percent(value.minimumBatteryPercent) &&
    text(value.recoveryInstructions)
  );
}

export function bindingState(value: unknown): value is BindingState {
  return (
    object(value) &&
    binding(value.binding) &&
    nullable(telemetry, value.telemetry) &&
    choice(value.connection, ["connected", "disconnected", "unknown"]) &&
    list(value.firmwareChoices, firmware) &&
    nullable(operation, value.activeOperation) &&
    nullable(operation, value.latestOperation) &&
    (value.connection !== "connected" ||
      (value.binding.status === "bound" && value.telemetry?.connection === "connected"))
  );
}

function childChoice(value: unknown): value is ChildChoice {
  return object(value) && isUuid(value.childId) && text(value.nickname);
}

export function children(value: unknown): value is ChildChoice[] {
  return list(value, childChoice);
}

export function guardianProof(value: unknown): value is GuardianProof {
  return object(value) && text(value.guardianProofRef) && isTimestamp(value.validUntil);
}

export function finished(status: Operation["status"]): boolean {
  return [
    "acknowledged",
    "read_back",
    "failed",
    "succeeded",
    "recovered",
    "recovery_required",
  ].includes(status);
}
