import assert from "node:assert/strict";
import test from "node:test";
import { deferred } from "./deferred.ts";
import { DraftBuffer, PageAudio, locationRoute, path, reconcile, savedText } from "../flow.ts";
import type { AudioPort, Pending } from "../flow.ts";
import type { Progress } from "../api/types.ts";

const child = crypto.randomUUID(),
  actor = crypto.randomUUID(),
  version = crypto.randomUUID(),
  page = crypto.randomUUID();
const stored: Progress = {
  childId: child,
  actorId: actor,
  bookVersionId: version,
  pageCount: 2,
  pageIndex: 0,
  revision: 2,
  createdAt: "2026-12-01T00:00:00Z",
  updatedAt: "2026-12-01T00:00:00Z",
  createdBy: actor,
  toolDraft: {
    entries: [{ pageId: page, pageIndex: 0, tool: "question", text: "已保存在本页的回答" }],
  },
};

test("封面直达精确书版本，独立书架和分类能按原来源返回", () => {
  const u = (p: string) => new URL(p, "https://test.invalid");
  const read = locationRoute(u(path("read", child, version, "动物", true)));
  assert.deepEqual(read, { mode: "read", child, version, category: "动物", fromMine: true });
  assert.equal(locationRoute(u(path("mine", child, null, "动物")))?.mode, "mine");
  assert.equal(locationRoute(u("/books/read?versionId=" + version)), null);
  assert.equal(
    locationRoute(u(path("read", child, version) + "&childId=" + crypto.randomUUID())),
    null,
  );
});
test("翻页、切工具和书籍保留各自草稿，换账号或儿童清空内存输入", () => {
  const m = new DraftBuffer();
  m.bind("session", actor, child);
  const one = m.key(version, page, "question"),
    two = m.key(version, page, "creation"),
    far = m.key(version, "another", "question");
  const other = m.key("another-book", page, "question"),
    saved = savedText(stored, page, "question");
  m.set(one, "尚未保存", saved);
  m.set(two, "创编原文", "");
  m.set(far, "另一页", "");
  m.set(other, "另一册", "");
  assert.equal(m.get(one, saved), "尚未保存");
  assert.equal(m.get(far, ""), "另一页");
  m.bind("session", actor, child);
  m.forget(two);
  assert.equal(m.get(other, ""), "另一册");
  assert.equal(m.get(two, ""), "");
  assert.ok(m.dirty);
  m.bind("new-session", "new-actor", child);
  assert.equal(m.dirty, false);
  m.set(one, "不要带到别家", "");
  m.bind("new-session", "new-actor", "other-child");
  assert.equal(m.get(one, ""), "");
});
test("结果不确定时只认可当前同儿童、书页、工具和版本的事实", () => {
  const p: Pending = {
    actorId: actor,
    childId: child,
    version,
    key: crypto.randomUUID(),
    body: {
      pageIndex: 0,
      expectedRevision: 1,
      toolDraft: { pageId: page, tool: "question", text: "已保存在本页的回答" },
    },
  };
  assert.equal(reconcile(p, stored), "observed");
  assert.equal(reconcile(p, { ...stored, revision: 1 }), "retry");
  for (const changed of [
    { ...stored, revision: 3 },
    { ...stored, childId: crypto.randomUUID() },
    { ...stored, actorId: crypto.randomUUID() },
    { ...stored, bookVersionId: crypto.randomUUID() },
    { ...stored, pageIndex: 1 },
    { ...stored, toolDraft: null },
  ])
    assert.equal(reconcile(p, changed), "conflict");
});
class Clip extends EventTarget implements AudioPort {
  src = "";
  preload: HTMLMediaElement["preload"] = "none";
  pauses = 0;
  loads = 0;
  started = deferred<void>();
  play() {
    return this.started.promise;
  }
  pause() {
    this.pauses++;
  }
  removeAttribute() {
    this.src = "";
  }
  load() {
    this.loads++;
  }
}
test("两次主动朗读互斥，离开后迟到的播放、结束或错误均不能恢复声音", async () => {
  const clips: Clip[] = [],
    messages: string[] = [];
  const player = new PageAudio(
    (msg) => messages.push(msg),
    () => {
      const clip = new Clip();
      clips.push(clip);
      return clip;
    },
  );
  assert.equal(clips.length, 0);
  const first = player.play("/page1"),
    second = player.play("/page2");
  const [a, b] = clips;
  assert.ok(a && b);
  assert.equal(a.pauses, 1);
  assert.equal(a.src, "");
  a.started.resolve();
  await first;
  a.dispatchEvent(new Event("ended"));
  assert.deepEqual(messages, []);
  b.started.resolve();
  await second;
  assert.deepEqual(messages, ["正在朗读本页。"]);
  player.stop();
  b.dispatchEvent(new Event("error"));
  assert.equal(b.pauses, 1);
  assert.equal(b.loads, 1);
  assert.equal(player.active, false);
  assert.deepEqual(messages, ["正在朗读本页。"]);
});
