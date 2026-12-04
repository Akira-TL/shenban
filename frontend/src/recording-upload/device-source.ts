import { DeviceApi, message } from "../devices/api.ts";
import { mountDeviceCapture } from "../devices/capture/index.ts";
import { sameId } from "../grants/api/primitives.ts";
import { recordingScope } from "./client.ts";

interface Hooks {
  readonly beforeStart: () => void;
  readonly onRecordingReady: (recordingId: string) => void;
  readonly recordingAccess: AbortSignal;
  readonly onAccessLost: (message: string) => void;
}

export async function selectRecordingDevice(
  root: HTMLElement,
  childId: string,
  signal: AbortSignal,
  hooks: Hooks,
): Promise<void> {
  const status = document.createElement("p");
  status.setAttribute("role", "status");
  status.tabIndex = -1;
  status.textContent = "正在核对录音许可和当前儿童的外接设备。";
  root.replaceChildren(status);
  status.focus({ preventScroll: true });
  const available = AbortSignal.any([signal, hooks.recordingAccess]);
  let mounted = false;
  const showUnavailable = () => {
    if (mounted || signal.aborted) return;
    status.textContent = "录音权限已失效，本页无法继续外设录音。";
    root.replaceChildren(status);
  };
  hooks.recordingAccess.addEventListener("abort", showUnavailable, { once: true, signal });
  if (hooks.recordingAccess.aborted) showUnavailable();

  try {
    const scope = await recordingScope(childId, available);
    available.throwIfAborted();
    const delay = Math.min(Math.max(0, scope.expires - performance.now()), 2147483647);
    const expiry = setTimeout(() => hooks.onAccessLost("儿童会话已到期。"), delay);
    available.addEventListener("abort", () => clearTimeout(expiry), { once: true });
    const workspace = await new DeviceApi(scope.csrf, available).workspace(childId);
    available.throwIfAborted();
    if (!sameId(workspace.childId, childId)) throw new Error("设备与当前儿童不一致。");
    const options = workspace.configured
      ? workspace.bindings.filter(
          (device) =>
            sameId(device.childId, childId) &&
            device.status === "bound" &&
            device.capabilities.stopRecording,
        )
      : [];
    status.textContent = options.length
      ? "选择本次采音的外接设备。"
      : "当前儿童没有可核对的采音外设。请返回使用手机麦克风，或请监护人打开设备管理。";
    for (const device of options) {
      const entry = document.createElement("button");
      entry.className = "c02-secondary";
      entry.type = "button";
      entry.textContent = `${device.name} · 尾号 ${device.identifierSuffix}`;
      entry.addEventListener(
        "click",
        () => {
          if (available.aborted) return;
          if (scope.expires <= performance.now()) {
            hooks.onAccessLost("儿童会话已到期。");
            return;
          }
          mounted = true;
          status.textContent = `已选择 ${entry.textContent}。`;
          root.replaceChildren(status);
          const { sessionId, csrf } = scope;
          mountDeviceCapture(
            root,
            { childId, bindingId: device.bindingId, sessionId, csrf, signal },
            hooks,
          );
          status.focus({ preventScroll: true });
        },
        { signal: available },
      );
      root.append(entry);
    }
  } catch (error: unknown) {
    if (!available.aborted) status.textContent = message(error, "暂时无法核对外接麦克风。");
  }
}
