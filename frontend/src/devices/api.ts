import { AccountError, restoreSession } from "../account/api.ts";
import type { IdentityResponse } from "../account/contracts.ts";
import { readChildMode, WorkspaceError } from "../child-workspace/session.ts";
import { isTimestamp, isUuid } from "../grants/api/primitives.ts";
import {
  binding,
  bindingState,
  children,
  guardianProof,
  object,
  operation,
  pairing,
  scan,
  workspace,
  type Binding,
  type Operation,
  type PhysicalAction,
  type Platform,
  type Setting,
} from "./contracts.ts";

export class DeviceError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(message: string, status = 0, code = "") {
    super(message);
    this.status = status;
    this.code = code;
  }
}

interface RequestOptions {
  method?: "POST" | "DELETE";
  body?: object;
  key?: string;
}

export interface VerifiedContext {
  api: DeviceApi;
  identity: IdentityResponse;
  childId: string | null;
}

export async function deviceContext(signal: AbortSignal): Promise<VerifiedContext> {
  const deadline = AbortSignal.any([signal, AbortSignal.timeout(12000)]);
  try {
    const identity = await restoreSession(deadline);
    if (identity.data.status !== "active") throw new DeviceError("当前会话无法使用设备管理。", 403);
    const api = new DeviceApi(identity.meta.csrfToken, signal);
    if (identity.data.roles.includes("child")) {
      const mode = await readChildMode(deadline);
      if (!mode.data || mode.meta.sessionId !== identity.meta.sessionId) {
        throw new DeviceError("请由监护人重新打开当前儿童工作区。", 403);
      }
      return { api, identity, childId: mode.data.childId };
    }
    if (!identity.data.roles.includes("guardian"))
      throw new DeviceError("设备功能需要当前儿童的监护会话。", 403);
    return { api, identity, childId: null };
  } catch (error: unknown) {
    if (error instanceof AccountError || error instanceof WorkspaceError)
      throw new DeviceError(error.message, error.status);
    throw error;
  }
}

export class DeviceApi {
  readonly #csrf: string;
  readonly #signal: AbortSignal;

  constructor(csrf: string, signal: AbortSignal) {
    this.#csrf = csrf;
    this.#signal = signal;
  }

  async request<T>(
    path: string,
    guard: (value: unknown) => value is T,
    options: RequestOptions = {},
  ): Promise<T> {
    const headers = new Headers({ Accept: "application/json" });
    if (options.method) headers.set("X-CSRF-Token", this.#csrf);
    if (options.key) headers.set("Idempotency-Key", options.key);
    if (options.body) headers.set("Content-Type", "application/json");
    const response = await fetch(`/api/v1${path}`, {
      method: options.method ?? "GET",
      headers,
      credentials: "same-origin",
      mode: "same-origin",
      redirect: "error",
      cache: "no-store",
      signal: AbortSignal.any([this.#signal, AbortSignal.timeout(15000)]),
      ...(options.body ? { body: JSON.stringify(options.body) } : {}),
    });
    const value: unknown = await response.json().catch(() => null);
    if (!response.ok) {
      const error = object(value) && object(value.error) ? value.error : null;
      const message =
        typeof error?.message === "string" ? error.message : "无法核对设备服务，请稍后重新读取。";
      throw new DeviceError(
        message,
        response.status,
        typeof error?.code === "string" ? error.code : "",
      );
    }
    if (
      !object(value) ||
      !object(value.meta) ||
      !isUuid(value.meta.requestId) ||
      !isTimestamp(value.meta.serverTime) ||
      response.headers.get("X-Request-ID") !== value.meta.requestId ||
      !guard(value.data)
    ) {
      throw new DeviceError("设备回执格式无法核对，请重新读取。");
    }
    return value.data;
  }

  children() {
    return this.request("/children", children);
  }
  workspace(childId: string) {
    return this.request(`/children/${childId}/device-bindings`, workspace);
  }

  startScan(childId: string, platform: Platform, platformRef: string, key: string) {
    return this.request("/device-scans", scan, {
      method: "POST",
      body: { childId, platform, platformRef },
      key,
    });
  }

  scan(scanId: string, stop = false) {
    return this.request(`/device-scans/${scanId}`, scan, stop ? { method: "DELETE" } : {});
  }

  startPair(scanId: string, deviceId: string, key: string) {
    return this.request(`/device-scans/${scanId}/pairings`, pairing, {
      method: "POST",
      body: { deviceId },
      key,
    });
  }

  pairing(pairingId: string, stop = false) {
    return this.request(`/device-pairings/${pairingId}`, pairing, stop ? { method: "DELETE" } : {});
  }

  bind(
    childId: string,
    deviceId: string,
    protocolVersion: string,
    pairingProof: string,
    key: string,
  ) {
    return this.request("/device-bindings", binding, {
      method: "POST",
      body: { childId, deviceId, protocolVersion, pairingProof },
      key,
    });
  }

  binding(bindingId: string) {
    return this.request(`/device-bindings/${bindingId}`, bindingState);
  }

  confirm(
    resource: Binding,
    action: PhysicalAction,
    credential: string,
    firmwareVersionId: string | null,
    upgradeJobId: string | null,
  ) {
    return this.request(
      `/device-bindings/${resource.bindingId}/guardian-confirmations`,
      guardianProof,
      {
        method: "POST",
        body: {
          action,
          credential,
          expectedRevision: resource.revision,
          firmwareVersionId,
          upgradeJobId,
        },
      },
    );
  }

  command(
    resource: Binding,
    type: Setting,
    desiredValue: number | boolean,
    deviceRevision: number,
    id: string,
  ) {
    return this.request(`/devices/${resource.deviceId}/commands`, operation, {
      method: "POST",
      body: { commandId: id, type, desiredValue, expectedDeviceRevision: deviceRevision },
      key: id,
    });
  }

  unbind(resource: Binding, guardianProofRef: string, key: string) {
    return this.request(`/device-bindings/${resource.bindingId}`, operation, {
      method: "DELETE",
      body: { guardianProofRef, expectedRevision: resource.revision },
      key,
    });
  }

  upgrade(resource: Binding, firmwareVersionId: string, guardianProofRef: string, key: string) {
    return this.request(`/devices/${resource.deviceId}/firmware-upgrades`, operation, {
      method: "POST",
      body: { firmwareVersionId, guardianProofRef },
      key,
    });
  }

  recover(resource: Binding, jobId: string, guardianProofRef: string, key: string) {
    return this.request(
      `/devices/${resource.deviceId}/firmware-upgrades/${jobId}/recoveries`,
      operation,
      {
        method: "POST",
        body: { guardianProofRef },
        key,
      },
    );
  }

  status(resource: Binding, kind: Operation["kind"], id: string) {
    const { bindingId, deviceId } = resource;
    switch (kind) {
      case "command":
        return this.request(`/devices/${deviceId}/commands/${id}`, operation);
      case "unbind":
        return this.request(`/device-bindings/${bindingId}/unbind-jobs/${id}`, operation);
      case "upgrade":
        return this.request(`/devices/${deviceId}/firmware-upgrades/${id}`, operation);
      case "recover":
        return this.request(`/devices/${deviceId}/firmware-recoveries/${id}`, operation);
    }
  }
}

export function message(error: unknown, fallback: string): string {
  return error instanceof Error && !(error instanceof DOMException) ? error.message : fallback;
}

export function sameBinding(bind: Binding, bindingId: string, childId: string): boolean {
  return bind.childId === childId && bind.bindingId === bindingId;
}

export function sessionRemaining(context: VerifiedContext): number {
  const { sessionExpiresAt, serverTime } = context.identity.meta;
  return Math.max(0, Math.min(Date.parse(sessionExpiresAt) - Date.parse(serverTime), 2147483647));
}
