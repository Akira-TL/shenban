import {
  isUuid,
  isPositiveInteger,
  isTimestamp,
  noLaterThan,
  isList,
  onlyKeys,
  isObject,
  unique,
} from "../member-invitations/primitives.ts";
import { normalize, type Scene, type SceneScope, type SceneChange } from "./contracts.ts";

export class SceneError extends Error {
  constructor(
    message: string,
    readonly status = 0,
    readonly code = "",
    readonly unknownOutcome = false,
  ) {
    super(message);
  }
}

interface Meta {
  readonly requestId: string;
  readonly serverTime: string;
  readonly revision: number | null;
  readonly operationId: string | null;
  readonly nextCursor: null;
  readonly hasMore: false;
}

interface SceneActor {
  readonly userId: string;
  readonly csrfToken: string;
}

export interface PhraseSubmission {
  readonly childId: string;
  readonly sceneId: string;
  readonly text: string;
  readonly key: string;
}

type WireKey =
  | keyof Scene
  | keyof Meta
  | "data"
  | "meta"
  | "error"
  | "code"
  | "sessionId"
  | "sourceText"
  | "editDraft"
  | "phraseId"
  | "rawText"
  | "candidates"
  | "recordingId"
  | "confirmedText"
  | "confirmedRevision"
  | "status"
  | "result";

function record(value: unknown): value is Partial<Readonly<Record<WireKey, unknown>>> {
  return isObject(value);
}

function validText(value: unknown, limit: number): value is string {
  return (
    typeof value === "string" &&
    value.length > 0 &&
    value === normalize(value) &&
    [...value].length <= limit
  );
}

function isScene(value: unknown): value is Scene {
  return (
    record(value) &&
    onlyKeys(value, [
      "sceneId",
      "childId",
      "name",
      "phrases",
      "source",
      "revision",
      "createdAt",
      "updatedAt",
      "createdBy",
      "dataOrigin",
    ]) &&
    isUuid(value.sceneId) &&
    isUuid(value.createdBy) &&
    ((value.source === "system" && value.childId === null && value.dataOrigin === "real") ||
      (value.source === "custom" &&
        isUuid(value.childId) &&
        (value.dataOrigin === "synthetic" || value.dataOrigin === "real"))) &&
    validText(value.name, 12) &&
    isList(value.phrases, (v): v is string => validText(v, 30)) &&
    value.phrases.length >= 1 &&
    value.phrases.length <= 4 &&
    isPositiveInteger(value.revision) &&
    isTimestamp(value.createdAt) &&
    isTimestamp(value.updatedAt) &&
    noLaterThan(value.createdAt, value.updatedAt)
  );
}

function isMeta(value: unknown): value is Meta {
  return (
    record(value) &&
    isUuid(value.requestId) &&
    isTimestamp(value.serverTime) &&
    (value.revision === null || isPositiveInteger(value.revision)) &&
    (value.operationId === null || isUuid(value.operationId)) &&
    value.nextCursor === null &&
    value.hasMore === false
  );
}

function responseError(status: number, payload: unknown, write: boolean): SceneError {
  const error = record(payload) && record(payload.error) ? payload.error : null;
  const code = typeof error?.code === "string" ? error.code : "";
  const message =
    status === 401
      ? "登录已失效，请重新核验当前儿童。"
      : status === 403
        ? "当前账号无法使用这个儿童的场景，请重新核验。"
        : status === 404
          ? "场景或儿童当前不可访问，请重新读取。"
          : code === "SCENE_NAME_EXISTS"
            ? "已有同名场景，请更换名称。"
            : code === "REVISION_CONFLICT"
              ? "场景已被修改，请核对最新内容再决定。"
              : status === 409
                ? "提交与当前场景不一致，请重新核对。"
                : status === 422
                  ? "请核对场景名称、短语和版本。"
                  : "场景服务暂时不可用，请稍后再试。";
  return new SceneError(message, status, code, write && (status >= 500 || status === 408));
}

async function request(
  path: string,
  method: string,
  signal: AbortSignal,
  headers = new Headers(),
  body?: string,
) {
  const write = method !== "GET";
  if (signal.aborted) throw new SceneError("已停止本次请求。");
  try {
    const response = await fetch("/api/v1" + path, {
      method,
      body,
      headers,
      signal: AbortSignal.any([signal, AbortSignal.timeout(15000)]),
      credentials: "same-origin",
      mode: "same-origin",
      cache: "no-store",
      redirect: "error",
    });
    if (method === "DELETE" && response.status === 204) return { data: null, meta: null };
    const payload: unknown = await response.json().catch(() => null);
    if (!response.ok) throw responseError(response.status, payload, write);
    const requestId = response.headers.get("X-Request-ID");
    if (
      response.status !== (method === "POST" ? 201 : 200) ||
      response.redirected ||
      !response.headers.get("Content-Type")?.startsWith("application/json") ||
      !record(payload) ||
      !isMeta(payload.meta) ||
      (requestId !== null && requestId !== payload.meta.requestId)
    )
      throw new SceneError("场景回执无法核对，请重新读取。", 0, "CONTRACT", write);
    return { data: payload.data, meta: payload.meta };
  } catch (error) {
    if (error instanceof SceneError) throw error;
    throw new SceneError("场景请求中断或超时，请重新核对。", 0, "", write);
  }
}

export async function readScenes(
  scope: SceneScope,
  signal: AbortSignal,
): Promise<readonly Scene[]> {
  if (scope.childId !== null && !isUuid(scope.childId)) throw new SceneError("儿童标识无效。");
  const path = scope.childId ? `/children/${scope.childId}/scenes` : "/scenes/system";
  const { data, meta } = await request(path, "GET", signal);
  if (
    !meta ||
    meta.revision !== null ||
    meta.operationId !== null ||
    !isList(data, isScene) ||
    data.filter((item) => item.source === "system").length !== 8 ||
    !unique(data.map((item) => item.sceneId)) ||
    !unique(data.map((item) => item.name)) ||
    data.some(
      (item) =>
        (item.source === "custom" && item.childId !== scope.childId) ||
        !noLaterThan(item.updatedAt, meta.serverTime),
    )
  )
    throw new SceneError("场景清单与当前儿童或系统目录不一致，请重新读取。");
  return data;
}

export async function readBasicPhrases(signal: AbortSignal): Promise<readonly string[]> {
  const { data, meta } = await request("/scenes/basic-phrases", "GET", signal);
  if (
    !meta ||
    meta.operationId !== null ||
    meta.revision !== null ||
    !isList(data, (v): v is string => validText(v, 30))
  )
    throw new SceneError("基础短语暂时无法核对。");
  return data;
}

export async function writeScene(
  childId: string,
  change: SceneChange,
  key: string,
  actor: SceneActor,
  signal: AbortSignal,
): Promise<Scene | null> {
  if (
    !isUuid(childId) ||
    !isUuid(key) ||
    !isUuid(actor.userId) ||
    !actor.csrfToken ||
    (change.kind !== "create" &&
      (change.base.source !== "custom" || change.base.childId !== childId))
  )
    throw new SceneError("请重新核对当前儿童及自定义场景。");
  const headers = new Headers({
    "Content-Type": "application/json",
    Accept: "application/json",
    "Idempotency-Key": key,
    "X-CSRF-Token": actor.csrfToken,
  });
  const path =
    change.kind === "create" ? `/children/${childId}/scenes` : `/scenes/${change.base.sceneId}`;
  const body =
    change.kind === "create"
      ? change.content
      : change.kind === "delete"
        ? { expectedRevision: change.base.revision }
        : { ...change.content, expectedRevision: change.base.revision };
  const method = change.kind === "create" ? "POST" : change.kind === "update" ? "PATCH" : "DELETE";
  const { data, meta } = await request(path, method, signal, headers, JSON.stringify(body));
  if (change.kind === "delete" && meta === null) return null;
  if (
    change.kind === "delete" ||
    !meta ||
    !isScene(data) ||
    data.source !== "custom" ||
    data.childId !== childId ||
    meta.operationId !== key ||
    meta.revision !== data.revision ||
    !noLaterThan(data.updatedAt, meta.serverTime) ||
    data.revision !== (change.kind === "create" ? 1 : change.base.revision + 1) ||
    (change.kind === "create" && data.createdBy !== actor.userId) ||
    (change.kind === "update" &&
      (data.sceneId !== change.base.sceneId ||
        data.createdBy !== change.base.createdBy ||
        data.createdAt !== change.base.createdAt ||
        data.dataOrigin !== change.base.dataOrigin)) ||
    data.name !== change.content.name ||
    data.phrases.length !== change.content.phrases.length ||
    data.phrases.some((phrase, index) => phrase !== change.content.phrases[index])
  )
    throw new SceneError("保存回执与提交不符，请核对原操作。", 0, "CONTRACT", true);
  return data;
}

function phraseReceipt(
  data: unknown,
  meta: Meta | null,
  input: PhraseSubmission,
  actor: SceneActor,
): string {
  if (
    !record(data) ||
    !isUuid(data.sessionId) ||
    data.childId !== input.childId ||
    data.sceneId !== input.sceneId ||
    data.createdBy !== actor.userId ||
    data.source !== "phrase" ||
    data.sourceText !== input.text ||
    data.editDraft !== input.text ||
    !isUuid(data.phraseId) ||
    data.rawText !== null ||
    !Array.isArray(data.candidates) ||
    data.candidates.length !== 0 ||
    data.recordingId !== null ||
    data.confirmedText !== null ||
    data.confirmedRevision !== null ||
    data.status !== "awaiting_confirmation" ||
    data.revision !== 1 ||
    meta?.revision !== 1 ||
    meta.operationId !== input.key
  )
    throw new SceneError("表达会话的回执无法核对，请重新点选这一句。", 0, "CONTRACT", true);
  return data.sessionId;
}

export async function startPhraseSession(
  input: PhraseSubmission,
  actor: SceneActor,
  signal: AbortSignal,
  recovering: boolean,
): Promise<string> {
  const { childId, sceneId, text, key } = input;
  if (
    !isUuid(childId) ||
    !isUuid(sceneId) ||
    !isUuid(key) ||
    !isUuid(actor.userId) ||
    !actor.csrfToken
  )
    throw new SceneError("请重新核对当前儿童和要表达的短语。");
  const path = `/children/${childId}`;
  const lookup = async (): Promise<string | null> => {
    try {
      const { data, meta } = await request(
        `${path}/expression-session-operations/${key}`,
        "GET",
        signal,
      );
      if (!record(data) || data.operationId !== key || data.childId !== childId)
        throw new SceneError("原表达提交的回执无法核对。", 0, "CONTRACT", true);
      return phraseReceipt(data.result, meta, input, actor);
    } catch (error) {
      if (error instanceof SceneError && error.status === 404) return null;
      if (error instanceof SceneError && (error.status === 401 || error.status === 403))
        throw error;
      throw new SceneError("原表达提交仍待核对，请重新点选这一句。", 0, "", true);
    }
  };
  if (recovering) {
    const existing = await lookup();
    if (existing) return existing;
  }
  const headers = new Headers({
    "Content-Type": "application/json",
    Accept: "application/json",
    "Idempotency-Key": key,
    "X-CSRF-Token": actor.csrfToken,
  });
  try {
    const { data, meta } = await request(
      `${path}/expression-sessions`,
      "POST",
      signal,
      headers,
      JSON.stringify({ source: "phrase", sceneId, text }),
    );
    return phraseReceipt(data, meta, input, actor);
  } catch (error) {
    if (signal.aborted || !(error instanceof SceneError) || !error.unknownOutcome) throw error;
    const existing = await lookup();
    if (existing) return existing;
    throw new SceneError("表达提交暂未确认，请重新点选这一句。", 0, "", true);
  }
}
