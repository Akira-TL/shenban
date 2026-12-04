import { isStandardPreset } from "../personal-voice/presets.ts";
import type { PlaybackStatus, PlaybackVoice } from "./api.ts";
import type { DevicePlayback } from "./device-api.ts";

export type Stage =
  | PlaybackStatus
  | "loading"
  | "unavailable"
  | "ready"
  | "requesting"
  | "changing"
  | "uncertain"
  | "device_pending"
  | "device_unknown"
  | "device_disconnected"
  | "device_unavailable"
  | "device_cancelled";

export type Revocation = "context" | "service" | "voice_synthesis";

interface PlaybackState {
  readonly stage: Stage;
  readonly preset: PlaybackVoice | null;
  readonly useStandard: boolean;
  readonly deviceId: string | null;
  readonly device: DevicePlayback | null;
  readonly requestKey: string | null;
  readonly note: string;
  readonly revocation: Revocation | null;
}

const statusText: Record<Stage, string> = {
  loading: "正在读取可用的播报声线…",
  unavailable: "当前所选声线不可用。可以保留文字，或改用标准音色。",
  ready: "",
  requesting: "正在申请播报…",
  changing: "正在核对音频状态…",
  playing: "正在播报",
  paused: "播报已暂停",
  ended: "播报完成",
  stopped: "播报已停止",
  failed: "这次音频无法播放。已确认文字仍可展示。",
  uncertain: "本地音频已停止，服务器回执待核对。",
  device_pending: "正在等待外接设备的实际播报回执。",
  device_unknown: "外接设备的实际播报状态暂无法核实。",
  device_disconnected: "外接设备已断开。已确认文字仍可展示。",
  device_unavailable: "当前没有可用的外接播报通道。可以选择手机播放。",
  device_cancelled: "外接播报申请已取消，设备尚未收到启动指令。",
};

const revocationText: Record<Revocation, string> = {
  context: "播报会话需重新核对。",
  service: "必要服务授权已失效。",
  voice_synthesis: "个人声线合成用途已撤回。",
};

export function terminal(stage: Stage | "requested"): stage is "ended" | "stopped" | "failed" {
  return stage === "ended" || stage === "stopped" || stage === "failed";
}

export function deviceSettled(attempt: DevicePlayback): boolean {
  return (
    terminal(attempt.status) ||
    attempt.delivery === "unavailable" ||
    attempt.delivery === "cancelled"
  );
}

export function clock(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds));
  return `${Math.floor(whole / 60)
    .toString()
    .padStart(2, "0")}:${(whole % 60).toString().padStart(2, "0")}`;
}

function speakLabel(state: PlaybackState): string {
  const { stage, device, deviceId, revocation } = state;
  if (revocation && deviceId && device && !deviceSettled(device))
    return stage === "device_pending" ? "等待停播回执" : "核对设备停播";
  switch (stage) {
    case "playing":
      return "暂停播报";
    case "paused":
      return "继续播报";
    case "uncertain":
      return "核对播放回执";
    case "device_unknown":
      if (device) return "核对设备回执";
      break;
    case "device_disconnected":
      return "重新查询设备";
    case "device_pending":
      return "等待设备回执";
    case "unavailable":
      return revocation ? "播报不可用" : "重新检查声线";
  }
  if (revocation) return "播报不可用";
  return deviceId ? "通过外接设备播报" : "通过手机播报";
}

export function presentation(state: PlaybackState) {
  const { stage, device, deviceId, preset, revocation } = state;
  const controlsPlayback = !revocation && (stage === "playing" || stage === "paused");
  const deviceUnsettled = device !== null && !deviceSettled(device);
  const note = revocation === null ? "" : revocationText[revocation];
  let stateText = state.note || statusText[stage];
  if (revocation) {
    if (deviceUnsettled) {
      if (stage === "device_pending") stateText = "正在核对设备停播回执…";
      else if (stage === "device_disconnected") stateText = "设备已断开，停播结果待核对。";
      else if (
        device.commandAction === "stop" &&
        device.commandState === "rejected" &&
        device.delivery === "confirmed"
      )
        stateText = "设备已拒绝停播指令，停播结果待核对。";
      else stateText = "设备停播结果待核对。";
    } else if (deviceId && state.requestKey !== null) stateText = "设备播报申请结果待核对。";
    else if (stage === "device_unavailable") stateText = "设备播报未能开始。";
    else if (stage === "unavailable") stateText = "";
  }
  const voice =
    preset && !revocation && ["ready", "playing", "paused"].includes(stage)
      ? `${preset.kind === "preset" ? "普通话预设" : "专属声线"}「${preset.label}」`
      : "";
  const recheck =
    (deviceUnsettled && stage !== "device_pending") || (!deviceId && stage === "uncertain");
  const standardAvailable =
    ["unavailable", "ready", "failed", "device_unavailable"].includes(stage) ||
    (revocation === "voice_synthesis" && (terminal(stage) || stage === "device_cancelled"));
  return {
    status: [note, stateText, voice].filter(Boolean).join(" · "),
    speak: speakLabel(state),
    speakDisabled:
      ["loading", "requesting", "changing", "device_pending"].includes(stage) ||
      Boolean(revocation && !recheck),
    stopHidden: device ? !deviceUnsettled : !controlsPlayback,
    phoneHidden:
      Boolean(revocation) ||
      !deviceId ||
      ["loading", "playing", "paused", "requesting", "device_pending"].includes(stage),
    outputDisabled:
      Boolean(revocation) ||
      deviceUnsettled ||
      [
        "loading",
        "playing",
        "paused",
        "requesting",
        "changing",
        "uncertain",
        "device_pending",
      ].includes(stage),
    standardHidden:
      (revocation !== null && revocation !== "voice_synthesis") ||
      state.useStandard ||
      (preset?.kind === "preset" && isStandardPreset(preset)) ||
      !standardAvailable ||
      Boolean(deviceId && (state.requestKey || deviceUnsettled)),
    controlsPlayback,
  };
}
