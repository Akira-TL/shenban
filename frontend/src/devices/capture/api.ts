import { isPositiveInteger, isTimestamp, isUuid, sameId } from "../../grants/api/primitives.ts";
import { DeviceError } from "../api.ts";
import { object } from "../contracts.ts";

export interface CaptureScope {
  readonly childId: string;
  readonly bindingId: string;
  readonly sessionId: string;
  readonly csrf: string;
  readonly signal: AbortSignal;
}

export const captureLabels = {
  reserved: "已预留外设录音",
  starting: "等待设备采音回执",
  recording: "设备已确认开始采音",
  stopping: "等待设备停录回执",
  stopped: "设备已确认停录",
  unknown: "设备采音或停录状态待核对",
  rejected: "设备确认未开始采音",
  cancelled: "录音预留已取消",
} as const;
export type CaptureState = keyof typeof captureLabels;

interface Capability {
  readonly childId: string;
  readonly bindingId: string;
  readonly deviceId: string;
  readonly bindingRevision: number;
  readonly deviceRevision: number;
  readonly maxCaptureMs: number;
  readonly audioMime: "audio/wav" | null;
}

interface Manifest {
  readonly mime: "audio/wav";
  readonly byteSize: number;
  readonly durationMs: number;
  readonly sha256: string;
  readonly expiresAt: string;
}

export interface Capture {
  readonly captureId: string;
  readonly bindingId: string;
  readonly childId: string;
  readonly deviceId: string;
  readonly revision: number;
  readonly bindingRevision: number;
  readonly state: CaptureState;
  readonly connection: "connected" | "disconnected" | "unknown";
  readonly startCommandId: string;
  readonly stopCommandId: string;
  readonly captureDeadline: string | null;
  readonly receiptId: string | null;
  readonly observedAt: string | null;
  readonly discarded: boolean;
  readonly audio: Manifest | null;
}

interface Envelope<T> {
  readonly data: T;
  readonly serverTime: string;
}

function validCapability(value: unknown): value is Capability {
  return (
    object(value) &&
    isUuid(value.childId) &&
    isUuid(value.bindingId) &&
    isUuid(value.deviceId) &&
    isPositiveInteger(value.bindingRevision) &&
    isPositiveInteger(value.deviceRevision) &&
    isPositiveInteger(value.maxCaptureMs) &&
    value.maxCaptureMs >= 100 &&
    value.maxCaptureMs <= 30_000 &&
    (value.audioMime === null || value.audioMime === "audio/wav")
  );
}

function validWav(value: unknown): value is Manifest {
  return (
    object(value) &&
    value.mime === "audio/wav" &&
    isPositiveInteger(value.byteSize) &&
    value.byteSize >= 3244 &&
    value.byteSize <= 960_044 &&
    isPositiveInteger(value.durationMs) &&
    value.durationMs >= 100 &&
    value.durationMs <= 30_000 &&
    typeof value.sha256 === "string" &&
    /^[a-f0-9]{64}$/.test(value.sha256) &&
    isTimestamp(value.expiresAt)
  );
}

function validCapture(value: unknown): value is Capture {
  if (
    !object(value) ||
    !isUuid(value.captureId) ||
    !isUuid(value.childId) ||
    !isUuid(value.bindingId) ||
    !isUuid(value.deviceId) ||
    !isPositiveInteger(value.bindingRevision) ||
    !isPositiveInteger(value.revision) ||
    typeof value.state !== "string" ||
    !Object.hasOwn(captureLabels, value.state) ||
    !isUuid(value.startCommandId) ||
    !isUuid(value.stopCommandId) ||
    (value.connection !== "connected" &&
      value.connection !== "disconnected" &&
      value.connection !== "unknown") ||
    (value.captureDeadline !== null && !isTimestamp(value.captureDeadline)) ||
    (value.receiptId !== null && !isUuid(value.receiptId)) ||
    (value.observedAt !== null && !isTimestamp(value.observedAt)) ||
    typeof value.discarded !== "boolean" ||
    (value.audio !== null && !validWav(value.audio))
  )
    return false;
  if (value.state === "recording" || value.state === "stopped") {
    if (!value.receiptId || !value.observedAt) return false;
  }
  return value.audio === null || (value.state === "stopped" && !value.discarded);
}

function stopInput(capture: Capture, discard: boolean) {
  return {
    commandId: capture.stopCommandId,
    expectedBindingRevision: capture.bindingRevision,
    discard,
  };
}

function capturePath(capture: Capture): string {
  return `/device-recordings/${encodeURIComponent(capture.captureId)}`;
}

export class CaptureApi {
  constructor(readonly scope: CaptureScope) {}

  private async request<T>(
    path: string,
    expectedStatus: number,
    guard: (value: unknown) => value is T,
    signal: AbortSignal,
    write?: { readonly key?: string; readonly body: object },
  ): Promise<Envelope<T>> {
    const headers = new Headers({ Accept: "application/json" });
    if (write) {
      headers.set("Content-Type", "application/json");
      headers.set("X-CSRF-Token", this.scope.csrf);
      if (write.key) headers.set("Idempotency-Key", write.key);
    }
    const response = await fetch("/api/v1" + path, {
      method: write ? "POST" : "GET",
      headers,
      ...(write ? { body: JSON.stringify(write.body) } : {}),
      credentials: "same-origin",
      mode: "same-origin",
      redirect: "error",
      cache: "no-store",
      signal: AbortSignal.any([this.scope.signal, signal, AbortSignal.timeout(35_000)]),
    });
    const raw: unknown = await response.json().catch(() => null);
    this.scope.signal.throwIfAborted();
    signal.throwIfAborted();
    if (response.status !== expectedStatus) {
      const error = object(raw) && object(raw.error) ? raw.error : null;
      throw new DeviceError(
        typeof error?.message === "string" ? error.message : "暂时无法核对外设录音。",
        response.status,
        typeof error?.code === "string" ? error.code : "",
      );
    }
    if (
      !object(raw) ||
      !object(raw.meta) ||
      !isUuid(raw.meta.requestId) ||
      response.headers.get("X-Request-ID") !== raw.meta.requestId ||
      !isTimestamp(raw.meta.serverTime) ||
      !guard(raw.data)
    ) {
      throw new DeviceError("外设录音回执无法核对。");
    }
    return { data: raw.data, serverTime: raw.meta.serverTime };
  }

  private bindingPath(): string {
    if (!isUuid(this.scope.bindingId) || !isUuid(this.scope.childId))
      throw new DeviceError("请先选择实际绑定的外设。");
    return `/device-bindings/${this.scope.bindingId}`;
  }

  private checked<T extends Pick<Capture, "bindingId" | "childId">>(
    envelope: Envelope<T>,
    captureId?: string,
  ): Envelope<T> {
    if (
      !sameId(envelope.data.bindingId, this.scope.bindingId) ||
      !sameId(envelope.data.childId, this.scope.childId) ||
      (captureId &&
        (!("captureId" in envelope.data) ||
          !isUuid(envelope.data.captureId) ||
          !sameId(envelope.data.captureId, captureId)))
    )
      throw new DeviceError("设备绑定或儿童已变化。", 403);
    return envelope;
  }

  async capability(signal: AbortSignal) {
    return this.checked(
      await this.request(
        this.bindingPath() + "/recording-capability",
        200,
        validCapability,
        signal,
      ),
    );
  }

  async current(signal: AbortSignal) {
    const result = await this.request(
      this.bindingPath() + "/recordings/current",
      200,
      (value): value is Capture | null => value === null || validCapture(value),
      signal,
    );
    return result.data === null
      ? null
      : this.checked({ data: result.data, serverTime: result.serverTime });
  }

  async reserve(capability: Capability, captureId: string, signal: AbortSignal) {
    return this.checked(
      await this.request(this.bindingPath() + "/recordings", 201, validCapture, signal, {
        key: captureId,
        body: {
          captureId,
          expectedBindingRevision: capability.bindingRevision,
          expectedDeviceRevision: capability.deviceRevision,
        },
      }),
      captureId,
    );
  }

  async start(capture: Capture, signal: AbortSignal) {
    return this.checked(
      await this.request(capturePath(capture) + "/start", 202, validCapture, signal, {
        key: capture.startCommandId,
        body: { commandId: capture.startCommandId, expectedRevision: capture.revision },
      }),
      capture.captureId,
    );
  }

  async stop(capture: Capture, discard: boolean, signal: AbortSignal) {
    return this.checked(
      await this.request(capturePath(capture) + "/stop", 202, validCapture, signal, {
        key: capture.stopCommandId,
        body: stopInput(capture, discard),
      }),
      capture.captureId,
    );
  }

  async status(capture: Capture, signal: AbortSignal) {
    return this.checked(
      await this.request(capturePath(capture), 200, validCapture, signal),
      capture.captureId,
    );
  }

  discardOnLeave(capture: Capture): void {
    if (
      !sameId(capture.bindingId, this.scope.bindingId) ||
      !sameId(capture.childId, this.scope.childId)
    )
      return;
    void fetch("/api/v1" + capturePath(capture) + "/stop", {
      method: "POST",
      credentials: "same-origin",
      mode: "same-origin",
      keepalive: true,
      redirect: "error",
      cache: "no-store",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": this.scope.csrf,
        "Idempotency-Key": capture.stopCommandId,
      },
      body: JSON.stringify(stopInput(capture, true)),
    }).catch(() => {});
  }

  async audio(capture: Capture, signal: AbortSignal): Promise<Blob> {
    if (!capture.audio || !capture.receiptId || capture.state !== "stopped" || capture.discarded)
      throw new DeviceError("请先取得可提交的设备录音。", 409);
    const response = await fetch("/api/v1" + capturePath(capture) + "/audio", {
      method: "POST",
      credentials: "same-origin",
      mode: "same-origin",
      redirect: "error",
      cache: "no-store",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": this.scope.csrf,
        Accept: "audio/wav",
      },
      body: JSON.stringify({
        expectedRevision: capture.revision,
        stoppedReceiptId: capture.receiptId,
      }),
      signal: AbortSignal.any([this.scope.signal, signal, AbortSignal.timeout(120_000)]),
    });
    const length = response.headers.get("Content-Length");
    if (
      !response.ok ||
      response.headers.get("Content-Type") !== "audio/wav" ||
      (length !== null && length !== String(capture.audio.byteSize))
    ) {
      void response.body?.cancel().catch(() => {});
      throw new DeviceError("外设录音未能按当前授权读取，请核对原停录回执。", response.status);
    }
    const blob = await response.blob();
    signal.throwIfAborted();
    this.scope.signal.throwIfAborted();
    if (blob.size !== capture.audio.byteSize)
      throw new DeviceError("外设录音字节数与签名清单不符。");
    return blob;
  }
}
