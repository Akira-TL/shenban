import type { TestContext } from "node:test";
import type { CaptureOptions } from "../../audio/capture.ts";
import { encodeWav } from "../../audio/wav.ts";
import type { RecordingJob, UploadContext } from "../contracts.ts";
import { RecordingFlow } from "../flow.ts";

export const id = (n: number): string => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
export const child = id(1),
  session = id(2),
  consent = id(3),
  upload = id(4),
  jobId = id(5);
export const base = "/api/v1/recordings/uploads";
export const workspace = "/api/v1/session/child";
export const config = `/api/v1/children/${child}/recording-upload-context?purpose=service`;
export const reservation = {
  uploadId: upload,
  uploadUrl: `${base}/${upload}/content`,
  expiresAt: "2026-12-02T08:10:00Z",
};
export const context: UploadContext = {
  childId: child,
  purpose: "service",
  consentId: consent,
  available: true,
  fixtureOnly: false,
  reason: null,
  mime: "audio/wav",
  maxBytes: 960044,
  minDurationMs: 100,
  maxDurationMs: 30000,
  sampleRate: 16000,
  channels: 1,
};
const requestId = id(6),
  serverTime = "2026-12-02T08:00:00Z";
export function mode(sessionId = session, childId = child, audio = true): Response {
  return Response.json(
    {
      data: {
        childId,
        nickname: "测试小星",
        timezone: "Asia/Shanghai",
        capabilities: audio
          ? ["expression.text", "expression.phrase", "reading", "expression.audio"]
          : ["expression.text", "expression.phrase", "reading"],
        dataOrigin: "synthetic",
      },
      meta: {
        sessionId,
        requestId,
        serverTime,
        csrfToken: "test-scoped-token",
        sessionExpiresAt: "2026-12-02T09:00:00Z",
      },
    },
    { headers: { "X-Request-ID": requestId } },
  );
}
export function reply(data: unknown, status = 200, revision: number | null = null): Response {
  return Response.json(
    {
      data,
      meta: {
        requestId,
        serverTime,
        revision,
        operationId: null,
        hasMore: false,
        nextCursor: null,
      },
    },
    { status, headers: { "X-Request-ID": requestId } },
  );
}
export function job(
  status: RecordingJob["status"],
  revision = 2,
  purpose: RecordingJob["inputSnapshot"]["purpose"] = "service",
): RecordingJob {
  return {
    jobId,
    childId: child,
    kind: "recording_processing",
    inputSnapshot: { uploadId: upload, purpose },
    status,
    progress: null,
    parentJobId: null,
    resultRef: status === "succeeded" ? id(7) : null,
    errorCode: status === "failed" ? "NO_AUDIO" : null,
    revision,
    createdBy: id(8),
    createdAt: serverTime,
    updatedAt: serverTime,
    dataOrigin: "synthetic",
  };
}
export function clip(value = 0.5, frames = 3200): Blob {
  return new Blob([encodeWav(new Float32Array(frames).fill(value))], { type: "audio/wav" });
}
class Capture {
  starts = 0;
  stops = 0;
  options?: CaptureOptions;
  wav = clip();
  failure = "";
  prepare(): void {}
  async start(options?: CaptureOptions): Promise<boolean> {
    this.starts++;
    if (this.failure) throw new Error(this.failure);
    this.options = options;
    return true;
  }
  async finish(): Promise<Blob> {
    return this.wav;
  }
  cancel(): void {
    this.stops++;
  }
}
export interface Call {
  url: string;
  init: RequestInit;
}
export function setup(
  t: TestContext,
  route?: (call: Call) => Response | Promise<Response> | undefined,
  authorization?: ConstructorParameters<typeof RecordingFlow>[3],
) {
  const capture = new Capture();
  const selection = { child };
  const calls: Call[] = [];
  const flow = new RecordingFlow(
    () => selection.child,
    () => {},
    capture,
    authorization,
  );
  t.mock.method(globalThis, "fetch", async (url: RequestInfo | URL, init: RequestInit = {}) => {
    const call = { url: String(url), init };
    calls.push(call);
    const override = route?.(call);
    if (override !== undefined) return override;
    if (url === workspace) return mode();
    if (url === config) return reply(context);
    if (url === base) return reply(reservation, 201);
    if (url === reservation.uploadUrl || init.method === "DELETE")
      return new Response(null, { status: 204 });
    if (url === `${base}/${upload}/complete`) return reply({ jobId }, 202);
    if (url === `/api/v1/jobs/${jobId}`) return reply(job("succeeded"), 200, 2);
    throw new Error("测试出现未声明的请求");
  });
  t.after(() => flow.suspend());
  return {
    flow,
    capture,
    selection,
    calls,
    writes: () => calls.filter((call) => call.init.method && call.init.method !== "GET"),
  };
}
export async function record(flow: RecordingFlow): Promise<void> {
  await flow.open();
  await flow.start();
  await flow.finish();
}
export function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((accept) => {
    resolve = accept;
  });
  return { resolve, promise };
}
