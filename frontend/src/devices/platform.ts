import { DeviceError } from "./api.ts";
import { object, platform, type Platform } from "./contracts.ts";

export type Permission = "prompt" | "granted" | "denied" | "blocked" | "unsupported";

export interface PlatformPermission {
  platform: Platform;
  status: Permission;
  platformRef?: string;
}

export interface DevicePlatformBridge {
  permission(): Promise<unknown>;
  authorize(context: { childId: string; sessionId: string }): Promise<unknown>;
}

declare global {
  interface Window {
    shenbanDevicePlatform?: DevicePlatformBridge;
  }
}

function permission(value: unknown): value is Permission {
  return ["prompt", "granted", "denied", "blocked", "unsupported"].some((item) => value === item);
}

function decode(value: unknown): PlatformPermission {
  if (!object(value) || !platform(value.platform) || !permission(value.status)) {
    throw new DeviceError("当前客户端无法核对附近设备权限。");
  }
  const platformRef =
    typeof value.platformRef === "string" && /^[\x21-\x7e]{1,512}$/.test(value.platformRef)
      ? value.platformRef
      : undefined;
  return {
    platform: value.platform,
    status: value.status,
    ...(platformRef ? { platformRef } : {}),
  };
}

async function awaitPermission(
  read: () => Promise<unknown>,
  signal: AbortSignal,
): Promise<PlatformPermission> {
  const deadline = AbortSignal.any([signal, AbortSignal.timeout(30000)]);
  deadline.throwIfAborted();
  const reply = await new Promise<unknown>((resolve, reject) => {
    const abort = () => reject(deadline.reason);
    deadline.addEventListener("abort", abort, { once: true });
    void Promise.resolve()
      .then(read)
      .then(resolve, reject)
      .finally(() => deadline.removeEventListener("abort", abort));
  });
  return decode(reply);
}

export async function platformPermission(signal: AbortSignal): Promise<PlatformPermission> {
  const bridge = window.shenbanDevicePlatform;
  if (!window.isSecureContext || !bridge) return { platform: "web", status: "unsupported" };
  return awaitPermission(() => bridge.permission(), signal);
}

export async function authorizePlatform(
  childId: string,
  sessionId: string,
  signal: AbortSignal,
): Promise<PlatformPermission> {
  const bridge = window.shenbanDevicePlatform;
  if (!window.isSecureContext || !bridge) return { platform: "web", status: "unsupported" };
  return awaitPermission(() => bridge.authorize({ childId, sessionId }), signal);
}

export function permissionMessage(result: PlatformPermission): string {
  if (result.status === "unsupported") return "此客户端暂无获准的附近设备接入。仍可使用手机播报。";
  if (result.status === "denied" || result.status === "blocked") {
    const setting = result.platform === "android" ? "附近设备权限" : "蓝牙访问权限";
    return result.status === "blocked"
      ? `请在系统设置中开启${setting}后返回。`
      : `尚未授予${setting}。`;
  }
  return "保持设备有电，开启系统蓝牙并把设备靠近手机。";
}
