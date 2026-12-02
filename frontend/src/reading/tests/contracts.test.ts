import assert from "node:assert/strict";
import test from "node:test";
import type { TestContext } from "node:test";
import { BookReader } from "../reader.ts";
import type { ReaderHost } from "../reader.ts";
import { DraftBuffer } from "../flow.ts";
import { deferred as pendingResponse } from "./deferred.ts";
import { catalog, position, readBook, ReadingError } from "../api/client.ts";
import { LibraryList } from "../list.ts";
import type { Asset, BookDetail, Meta, Progress } from "../api/types.ts";

const uuid = () => crypto.randomUUID();
const version = uuid(),
  childId = uuid(),
  actorId = uuid(),
  pageId = uuid(),
  instant = "2026-12-01T07:08:09.123456Z";
function asset(mime: string): Asset {
  const assetId = uuid();
  return {
    mime,
    assetId,
    versionId: version,
    byteSize: 80,
    sha256: "a".repeat(64),
    url: `/api/v1/contents/${version}/assets/${assetId}`,
  };
}
const cover = asset("image/png"),
  audio = asset("audio/wav"),
  image = asset("image/webp");
const sample = {
  type: "book",
  contentId: uuid(),
  versionId: version,
  version: 2,
  title: "合成书",
  category: "动物",
  locale: "zh-CN",
  coverAssetId: cover.assetId,
  assets: [cover.assetId, image.assetId, audio.assetId],
  pageCount: 1,
  itemCount: 0,
  available: true,
  dataOrigin: "synthetic",
  unavailableAssetIds: [],
  publishedAt: instant,
  validFrom: instant,
  expiresAt: null,
  reviewStatus: "approved",
  reviewRef: uuid(),
  reviewVersion: "合成审阅",
  licenseRef: uuid(),
  licenseVersion: "合成许可",
  assetRefs: [cover, image, audio],
  pages: [
    {
      pageId,
      pageIndex: 0,
      text: "这是一段合成正文。",
      imageAssetId: image.assetId,
      audioAssetId: audio.assetId,
      prompts: { readAlong: "跟读", question: "问答", expression: "说一说", creation: "创编" },
    },
  ],
} as const;
const doc: BookDetail = sample;
const meta: Meta = {
  requestId: uuid(),
  serverTime: instant,
  hasMore: false,
  nextCursor: null,
  revision: null,
  operationId: null,
};
const initial: Progress = {
  childId,
  actorId,
  bookVersionId: version,
  revision: 0,
  pageCount: 1,
  pageIndex: 0,
  toolDraft: null,
  createdAt: null,
  updatedAt: null,
  createdBy: null,
};
function reply(data: unknown, m: Meta = meta): Response {
  return new Response(JSON.stringify({ data, meta: m }), {
    status: 200,
    headers: { "Content-Type": "application/json", "X-Request-ID": m.requestId },
  });
}

function host(t: TestContext, signal: AbortSignal, verify: () => Promise<void>): ReaderHost {
  const previous = Object.getOwnPropertyDescriptor(globalThis, "document");
  Object.defineProperty(globalThis, "document", { configurable: true, value: { hidden: false } });
  t.after(() => {
    if (previous) Object.defineProperty(globalThis, "document", previous);
    else Reflect.deleteProperty(globalThis, "document");
  });
  return {
    subject: { actorId, childId },
    signal,
    version,
    back: "/books",
    buffer: new DraftBuffer(),
    pending: new Map(),
    draw: () => {},
    denied: (e) => {
      throw e;
    },
    verify,
    expires: () => {},
    session: {
      data: {
        userId: actorId,
        identityProvider: "local_research",
        identitySubject: actorId,
        displayName: "合成读者",
        status: "active",
        verifiedAt: null,
        roles: ["guardian"],
        memberships: [],
        guardianChildIds: [childId],
        capabilities: [],
      },
      meta: {
        sessionId: uuid(),
        requestId: uuid(),
        serverTime: instant,
        sessionExpiresAt: "2026-12-02T08:00:00Z",
        csrfToken: "仅供测试",
      },
    },
  };
}

test("首次打开已保存但应答丢失，再开时只读当前进度，不重复写入", async (t) => {
  let current = initial,
    writes = 0;
  t.mock.method(globalThis, "fetch", async (path: RequestInfo | URL, init?: RequestInit) => {
    if (String(path).startsWith("/api/v1/contents/"))
      return reply(sample, { ...meta, revision: 2 });
    if (init?.method === "PUT") {
      writes++;
      assert.deepEqual(JSON.parse(String(init.body)), { pageIndex: 0, expectedRevision: 0 });
      current = {
        ...initial,
        revision: 1,
        createdBy: actorId,
        updatedAt: instant,
        createdAt: instant,
      };
      throw new Error("仅应答丢失");
    }
    return reply(current, { ...meta, revision: current.revision });
  });
  const h = host(t, new AbortController().signal, () => Promise.resolve());
  await new BookReader(h).open();
  assert.equal(h.pending.size, 1);
  await new BookReader(h).open();
  assert.equal(writes, 1);
  assert.equal(h.pending.size, 0);
});

test("打开书页后切换儿童，迟到的复核不能向原书架发起首次记录", async (t) => {
  const verifying = pendingResponse<void>(),
    release = pendingResponse<void>();
  const abort = new AbortController();
  let writes = 0;
  t.mock.method(globalThis, "fetch", async (path: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === "PUT") writes++;
    return String(path).startsWith("/api/v1/contents/")
      ? reply(sample, { ...meta, revision: 2 })
      : reply(initial, { ...meta, revision: 0 });
  });
  const h = host(t, abort.signal, async () => {
    verifying.resolve();
    await release.promise;
  });
  const opening = new BookReader(h).open();
  await verifying.promise;
  abort.abort();
  release.resolve();
  await opening;
  assert.equal(writes, 0);
  assert.equal(h.pending.size, 0);
});

test("详情拒绝异版、异类媒体和伪页码，保留原页正文和配音", async (t) => {
  let value: unknown = sample;
  t.mock.method(globalThis, "fetch", async () => reply(value, { ...meta, revision: 2 }));
  const signal = new AbortController().signal;
  const good = await readBook(version, signal);
  assert.equal(good.pages[0]?.audioAssetId, audio.assetId);
  for (const change of [
    { versionId: uuid() },
    { pages: [{ ...sample.pages[0], pageIndex: 3 }] },
    { pages: [{ ...sample.pages[0], audioAssetId: image.assetId }] },
    { assetRefs: [cover, image, { ...audio, url: "https://other.invalid/audio" }] },
    { assetRefs: [cover, image, { ...audio, versionId: uuid() }] },
  ]) {
    value = { ...sample, ...change };
    await assert.rejects(readBook(version, signal), ReadingError);
  }
});
test("读取和保存绑定请求头、操作者和页标识，断线不报告已保存", async (t) => {
  const signal = new AbortController().signal;
  let result: unknown = initial,
    m: Meta = { ...meta, revision: 0 },
    drop = false;
  let last: RequestInit | undefined;
  t.mock.method(globalThis, "fetch", async (_: RequestInfo | URL, init?: RequestInit) => {
    last = init;
    if (drop) throw new Error("测试传输中断");
    return reply(result, m);
  });
  const subject = { actorId, childId };
  assert.equal((await position(subject, doc, signal)).revision, 0);
  result = { ...initial, childId: uuid() };
  await assert.rejects(position(subject, doc, signal), ReadingError);
  const key = uuid(),
    edit = { pageId, tool: "creation", text: "本页文字" } as const;
  const commit = {
    key,
    csrf: "synthetic-boundary-only",
    body: { pageIndex: 0, expectedRevision: 0, toolDraft: edit },
  };
  m = { ...meta, revision: 1, operationId: key };
  const saved = {
    ...initial,
    revision: 1,
    updatedAt: instant,
    createdAt: instant,
    createdBy: actorId,
    toolDraft: { entries: [{ ...edit, pageIndex: 0 }] },
  };
  result = saved;
  await position(subject, doc, signal, commit);
  assert.equal(last?.method, "PUT");
  assert.equal(new Headers(last?.headers).get("idempotency-key"), key);
  assert.equal(new Headers(last?.headers).get("x-csrf-token"), commit.csrf);
  for (const bad of [
    { ...saved, actorId: uuid() },
    { ...saved, bookVersionId: uuid() },
    { ...saved, toolDraft: { entries: [{ ...edit, pageId: uuid(), pageIndex: 0 }] } },
  ]) {
    result = bad;
    await assert.rejects(
      position(subject, doc, signal, commit),
      (e: unknown) => e instanceof ReadingError && e.uncertain,
    );
  }
  drop = true;
  await assert.rejects(
    position(subject, doc, signal, commit),
    (e: unknown) => e instanceof ReadingError && e.uncertain,
  );
});
test("切分类后迟到的目录请求不能填回旧卡片，下一页重复不能追加", async (t) => {
  const deferred = pendingResponse<Response>();
  let slow = true,
    count = 0;
  t.mock.method(globalThis, "fetch", async () => {
    if (slow) return deferred.promise;
    count++;
    return reply([sample], { ...meta, hasMore: true, nextCursor: "next" + count });
  });
  const a = new AbortController(),
    sub = { childId, actorId },
    old = new LibraryList(
      sub,
      false,
      "动物",
      a.signal,
      () => {},
      () => {},
    );
  const loading = old.load();
  a.abort();
  deferred.resolve(reply([sample]));
  await loading;
  assert.equal(old.books.length, 0);
  slow = false;
  const current = new LibraryList(
    sub,
    false,
    "动物",
    new AbortController().signal,
    () => {},
    () => {},
  );
  await current.load();
  await current.load();
  assert.equal(current.books.length, 1);
  assert.match(current.message, /重复/);
  await assert.rejects(catalog("情绪", null, new AbortController().signal), ReadingError);
});
