export const microphoneSettings =
  "在浏览器地址栏打开本站权限并允许麦克风。如设备限制了权限，请在系统设置中允许浏览器使用麦克风。";

export type MicrophoneIssue = "denied" | "missing" | "unavailable";

export async function microphoneIssue(signal: AbortSignal): Promise<MicrophoneIssue | null> {
  signal.throwIfAborted();
  if (!navigator.mediaDevices?.getUserMedia || typeof AudioContext === "undefined")
    return "unavailable";

  let stream: MediaStream | undefined;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
    signal.throwIfAborted();
    return stream.getAudioTracks().some((track) => track.readyState === "live") ? null : "missing";
  } catch (error) {
    signal.throwIfAborted();
    if (error instanceof DOMException) {
      if (error.name === "NotAllowedError" || error.name === "SecurityError") return "denied";
      if (error.name === "NotFoundError") return "missing";
    }
    return "unavailable";
  } finally {
    stream?.getTracks().forEach((track) => track.stop());
  }
}
