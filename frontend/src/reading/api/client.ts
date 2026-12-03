import { isErrorResponse } from "../../account/contracts.ts";
import { isList, isTimestamp, isUuid, noLaterThan } from "../../member-invitations/primitives.ts";
import { book, detail, meta, object, progress, shelfBook } from "./guards.ts";
import type { Book, BookDetail, Progress, Reply, Save, ShelfBook, Subject } from "./types.ts";

export class ReadingError extends Error {
  readonly status: number;
  readonly uncertain: boolean;
  constructor(message: string, status = 0, uncertain = false) {
    super(message);
    this.status = status;
    this.uncertain = uncertain;
  }
}
function invalid(write = false): never {
  throw new ReadingError("阅读响应与当前儿童、绘本或提交不一致，请重新核对。", 0, write);
}
async function request<T>(
  path: string,
  guard: (v: unknown) => v is T,
  signal: AbortSignal,
  init: RequestInit = {},
): Promise<Reply<T>> {
  const write = init.method === "PUT",
    combined = AbortSignal.any([signal, AbortSignal.timeout(15000)]);
  try {
    const res = await fetch("/api/v1" + path, {
      ...init,
      signal: combined,
      mode: "same-origin",
      credentials: "same-origin",
      redirect: "error",
      cache: "no-store",
      headers: { Accept: "application/json", ...init.headers },
    });
    const raw: unknown = await res.json().catch(() => null);
    combined.throwIfAborted();
    if (!res.ok)
      throw new ReadingError(
        isErrorResponse(raw) ? raw.error.message : "阅读服务暂不可用，请重试。",
        res.status,
        write && res.status >= 500,
      );
    if (
      res.status !== 200 ||
      res.redirected ||
      !res.headers.get("content-type")?.startsWith("application/json") ||
      !object(raw) ||
      !meta(raw.meta) ||
      res.headers.get("x-request-id") !== raw.meta.requestId ||
      !guard(raw.data)
    )
      invalid(write);
    const cacheUntil = res.headers.get("X-Reading-Cache-Until");
    return { data: raw.data, meta: raw.meta, ...(isTimestamp(cacheUntil) ? { cacheUntil } : {}) };
  } catch (error) {
    if (error instanceof ReadingError) throw error;
    throw new ReadingError(
      write ? "保存结果尚未确认，请核对当前进度。" : "读取中断，请重试。",
      0,
      write,
    );
  }
}
function active(item: Book, time: string): boolean {
  return (
    noLaterThan(item.publishedAt, time) &&
    noLaterThan(item.validFrom, time) &&
    (item.expiresAt === null || !noLaterThan(item.expiresAt, time))
  );
}
function checkPage<T>(
  reply: Reply<readonly T[]>,
  cursor: string | null,
  ids: readonly string[],
): void {
  if (
    reply.meta.revision !== null ||
    reply.meta.operationId !== null ||
    new Set(ids).size !== ids.length ||
    (reply.meta.hasMore && (!reply.data.length || reply.meta.nextCursor === cursor))
  )
    invalid();
}
export async function catalog(
  category: string | null,
  cursor: string | null,
  signal: AbortSignal,
): Promise<Reply<readonly Book[]>> {
  const q = new URLSearchParams({ type: "book", locale: "zh-CN" });
  if (category) q.set("category", category);
  if (cursor) q.set("cursor", cursor);
  const reply = await request("/contents?" + q, (v) => isList(v, book), signal);
  checkPage(
    reply,
    cursor,
    reply.data.map((b) => b.versionId),
  );
  if (
    !reply.data.every(
      (b) =>
        active(b, reply.meta.serverTime) &&
        b.locale.toLowerCase() === "zh-cn" &&
        (category === null || b.category === category),
    )
  )
    invalid();
  return reply;
}
export async function readBook(version: string, signal: AbortSignal): Promise<BookDetail> {
  const r = await request(`/contents/${version}`, detail, signal);
  if (
    r.data.versionId !== version ||
    r.meta.revision !== r.data.version ||
    r.meta.hasMore ||
    r.meta.operationId ||
    !active(r.data, r.meta.serverTime)
  )
    invalid();
  return r.data;
}
export async function shelf(
  s: Subject,
  cursor: string | null,
  signal: AbortSignal,
  limit = 20,
): Promise<Reply<readonly ShelfBook[]>> {
  const q = new URLSearchParams({ limit: String(limit) });
  if (cursor) q.set("cursor", cursor);
  const r = await request(
    `/children/${s.childId}/bookshelf?${q}`,
    (v) => isList(v, shelfBook),
    signal,
  );
  checkPage(
    r,
    cursor,
    r.data.map((b) => b.bookVersionId),
  );
  if (
    !r.data.every(
      (b) =>
        b.actorId === s.actorId &&
        b.childId === s.childId &&
        noLaterThan(b.updatedAt, r.meta.serverTime),
    )
  )
    invalid();
  return r;
}
export interface Commit {
  body: Save;
  key: string;
  csrf: string;
}
async function positionReply(
  s: Subject,
  book: BookDetail,
  signal: AbortSignal,
  commit?: Commit,
): Promise<Reply<Progress>> {
  const path = `/children/${s.childId}/reading-progress/${book.versionId}`;
  const init = commit
    ? {
        method: "PUT",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": commit.csrf,
          "Idempotency-Key": commit.key,
        },
        body: JSON.stringify(commit.body),
      }
    : {};
  const r = await request(path, progress, signal, init),
    p = r.data;
  if (
    p.childId !== s.childId ||
    p.actorId !== s.actorId ||
    p.bookVersionId !== book.versionId ||
    p.pageCount !== book.pageCount ||
    p.revision !== r.meta.revision ||
    r.meta.hasMore ||
    r.meta.operationId !== (commit?.key ?? null) ||
    (p.updatedAt !== null && !noLaterThan(p.updatedAt, r.meta.serverTime)) ||
    p.toolDraft?.entries.some((d) => book.pages[d.pageIndex]?.pageId !== d.pageId)
  )
    invalid(!!commit);
  if (commit) {
    const body = commit.body,
      edit = body.toolDraft;
    if (
      p.revision !== body.expectedRevision + 1 ||
      p.pageIndex !== body.pageIndex ||
      !isUuid(commit.key)
    )
      invalid(true);
    if (
      edit &&
      (p.toolDraft?.entries.find((e) => e.pageId === edit.pageId && e.tool === edit.tool)?.text ??
        "") !== edit.text
    )
      invalid(true);
  }
  return r;
}

export function readPosition(
  s: Subject,
  book: BookDetail,
  signal: AbortSignal,
): Promise<Reply<Progress>> {
  return positionReply(s, book, signal);
}

export async function position(
  s: Subject,
  book: BookDetail,
  signal: AbortSignal,
  commit?: Commit,
): Promise<Progress> {
  return (await positionReply(s, book, signal, commit)).data;
}
