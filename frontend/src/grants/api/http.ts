import type { ApiMeta } from "../../member-invitations/contracts.ts";
import { MemberInvitationError, memberInvitationRequest } from "../../member-invitations/http.ts";
import type { GrantReply, GrantWriteReply, SaveGrant } from "./contracts.ts";
import { GrantError, grantErrorDetails, invalidGrantReply, responseMessage } from "./errors.ts";
import { isGrantView } from "./guards.ts";
import { writeHeaders } from "./input.ts";
import { isGrantReply, isGrantWriteMeta } from "./metadata.ts";
import { isUuid } from "./primitives.ts";

function readError(error: unknown): GrantError {
  if (error instanceof GrantError) return error;
  if (!(error instanceof MemberInvitationError))
    return new GrantError("授权读取连接中断，请重新读取。", { kind: "network" });
  const kind =
    error.kind === "input"
      ? "input"
      : error.kind === "contract"
        ? "contract"
        : error.kind === "http"
          ? "response"
          : "network";
  return new GrantError(
    error.kind === "aborted"
      ? "授权读取已取消。"
      : error.kind === "timeout"
        ? "授权读取超时，请重新读取。"
        : kind === "contract"
          ? "授权响应未满足完整契约，请重新读取。"
          : responseMessage(error.status, error.details?.code ?? null),
    {
      kind,
      status: error.status,
      code: error.details?.code,
      requestId: error.requestId,
      currentRevision: error.details?.currentRevision,
      retryable: error.details?.retryable,
      retryAt: error.retryAt,
      interruption: error.kind === "aborted" || error.kind === "timeout" ? error.kind : null,
    },
  );
}

export async function readRequest<T, M extends ApiMeta>(
  path: string,
  guard: (data: unknown) => data is T,
  metaGuard: (meta: unknown) => meta is M,
  signal?: AbortSignal,
): Promise<GrantReply<T, M>> {
  try {
    const reply = await memberInvitationRequest(path, guard, new Headers(), signal, undefined, {
      metaGuard,
    });
    if (!metaGuard(reply.meta)) throw invalidGrantReply(reply.meta.requestId);
    return { data: reply.data, meta: reply.meta };
  } catch (error: unknown) {
    throw readError(error);
  }
}

function retryAt(response: Response): number | null {
  const header = response.headers.get("Retry-After");
  if (!header) return null;
  const time = /^\d+$/.test(header) ? Date.now() + Number(header) * 1000 : Date.parse(header);
  return Number.isSafeInteger(time) && time >= Date.now() ? time : null;
}

function interrupted(
  caller: AbortSignal | undefined,
  timeout: AbortSignal,
  response?: Response,
): GrantError {
  const interruption = caller?.aborted ? "aborted" : timeout.aborted ? "timeout" : null;
  const headerId = response?.headers.get("X-Request-ID");
  return new GrantError(
    interruption === "aborted"
      ? "授权提交已中断。"
      : interruption === "timeout"
        ? "授权提交超时。"
        : "授权提交网络连接中断。",
    {
      kind: "network",
      interruption,
      outcomeUnknown: true,
      status: response?.status,
      requestId: isUuid(headerId) ? headerId : null,
    },
  );
}

export async function putRequest(
  path: string,
  body: SaveGrant,
  key: string,
  csrf: string,
  signal?: AbortSignal,
): Promise<GrantWriteReply> {
  const headers = writeHeaders(key, csrf);
  if (signal?.aborted)
    throw new GrantError("授权提交已取消，本次未发送。", {
      kind: "network",
      interruption: "aborted",
    });
  const timeout = AbortSignal.timeout(15_000);
  const combined = signal ? AbortSignal.any([signal, timeout]) : timeout;
  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, {
      method: "PUT",
      headers,
      body: JSON.stringify(body),
      signal: combined,
      credentials: "same-origin",
      mode: "same-origin",
      cache: "no-store",
      redirect: "error",
    });
  } catch {
    throw interrupted(signal, timeout);
  }
  const headerId = response.headers.get("X-Request-ID");
  const requestId = isUuid(headerId) ? headerId : null;
  const json =
    response.headers.get("Content-Type")?.split(";", 1)[0]?.trim().toLowerCase() ===
    "application/json";
  let value: unknown;
  try {
    value = await response.json();
  } catch {
    if (combined.aborted) throw interrupted(signal, timeout, response);
    throw new GrantError("未收到完整的授权响应。", {
      kind: "contract",
      status: response.status,
      requestId,
      outcomeUnknown: true,
      retryAt: retryAt(response),
    });
  }
  if (combined.aborted) throw interrupted(signal, timeout, response);
  if (!response.ok) {
    const details =
      json && (headerId === null || requestId !== null) ? grantErrorDetails(value, headerId) : null;
    throw new GrantError(responseMessage(response.status, details?.code ?? null), {
      kind: "response",
      status: response.status,
      requestId: details?.requestId ?? requestId,
      code: details?.code,
      currentRevision: details?.currentRevision,
      fieldErrors: details?.fieldErrors,
      retryable: details?.retryable,
      retryAt: retryAt(response),
      outcomeUnknown: response.status >= 500 || response.status === 408 || details === null,
    });
  }
  if (
    response.status !== 200 ||
    !json ||
    response.redirected ||
    !isGrantReply(value, isGrantView, isGrantWriteMeta) ||
    (headerId !== null && value.meta.requestId !== requestId)
  )
    throw invalidGrantReply(requestId, true);
  return value;
}
