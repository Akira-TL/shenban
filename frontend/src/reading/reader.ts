import type { IdentityResponse } from "../account/contracts.ts";
import { accessClock, offlineDeadline } from "../child-context/offline-access.ts";
import { position, readBook, ReadingError, readPosition } from "./api/client.ts";
import type { BookDetail, Page, Progress, Save, Subject, Tool } from "./api/types.ts";
import { DraftBuffer, PageAudio, reconcile, savedText } from "./flow.ts";
import type { Pending } from "./flow.ts";
import { mountFollowAlong } from "./follow-along/index.ts";
import type { FollowAlongPanel } from "./follow-along/index.ts";
import type { OfflineReading } from "./offline.ts";
import { confirmAction } from "./ui/dom.ts";
import { reader } from "./ui/reader.ts";

export interface ReaderHost {
  subject: Subject;
  session: IdentityResponse;
  signal: AbortSignal;
  version: string;
  back: string;
  buffer: DraftBuffer;
  pending: Map<string, Pending>;
  offline?: OfflineReading;
  draw: () => void;
  denied: (error: unknown) => void;
  verify: () => Promise<void>;
  expires: (at: string) => void;
}
export class BookReader {
  private book: BookDetail | null = null;
  private progress: Progress | null = null;
  private selected: Tool | null = null;
  private busy = false;
  private listening: AbortController | null = null;
  private followAlong: FollowAlongPanel | null = null;
  private notice = "";
  private retryReady = false;
  private readonly h: ReaderHost;
  private readonly audio: PageAudio;
  private readonly scope: string;
  private readonly key: string;
  constructor(host: ReaderHost) {
    this.h = host;
    this.scope = [host.session.meta.sessionId, host.subject.actorId, host.subject.childId].join(
      "/",
    );
    this.key = `${this.scope}/${host.version}`;
    this.audio = new PageAudio((message) => {
      if (this.live()) {
        this.notice = message;
        this.h.draw();
      }
    });
  }
  private live(): boolean {
    return !this.h.signal.aborted && !document.hidden;
  }
  get hasUnsavedRecording(): boolean {
    return this.followAlong?.hasUnsavedRecording ?? false;
  }
  stop(): void {
    this.stopPageAudio();
    this.followAlong?.show(null);
  }
  stopPageAudio(): void {
    this.listening?.abort();
    this.listening = null;
    this.audio.stop();
  }
  private setProgress(value: Progress): void {
    this.progress = value;
    const imageId = this.book?.pages[value.pageIndex]?.imageAssetId;
    const image = this.book?.assetRefs.find((asset) => asset.assetId === imageId);
    if (image) void this.h.offline?.image(this.scope, value, image, this.h.signal);
  }
  private settle(pending: Pending, current: Progress): void {
    const edit = pending.body.toolDraft;
    if (edit) {
      const key = this.h.buffer.key(this.h.version, edit.pageId, edit.tool);
      const saved = savedText(current, edit.pageId, edit.tool);
      if (this.h.buffer.get(key, saved).trim().normalize("NFC") === saved)
        this.h.buffer.forget(key);
    }
    this.h.pending.delete(this.key);
    this.retryReady = false;
  }
  private inspect(pending: Pending, current: Progress): void {
    const result = reconcile(pending, current);
    if (result === "observed") {
      this.settle(pending, current);
      this.notice = "已重新核对当前保存的进度和草稿。";
    } else if (result === "conflict") {
      this.settle(pending, current);
      this.notice = "阅读记录已有其他修改。已载入最新进度，未提交的文字仍可核对。";
    } else {
      this.retryReady = true;
      this.notice = "当前进度尚未包含这次保存，可按原提交重试。";
    }
  }
  async open(): Promise<void> {
    const { subject, signal, version } = this.h;
    const book = await readBook(version, signal);
    if (!this.live()) return;
    const started = accessClock();
    const received = await readPosition(subject, book, signal);
    if (!this.live()) return;
    const current = received.data;
    const deadline = received.cacheUntil
      ? offlineDeadline(started, received.meta.serverTime, [received.cacheUntil, book.expiresAt])
      : null;
    const offline = deadline ? this.h.offline?.take(this.scope, version) : null;
    if (deadline) this.h.offline?.remember(this.scope, book, current, deadline);
    else this.h.offline?.clear();
    this.book = book;
    if (this.h.session.data.roles.includes("child")) {
      this.followAlong = mountFollowAlong({
        child: { childId: subject.childId, sessionId: this.h.session.meta.sessionId },
        book,
        signal,
        stopPageAudio: () => this.stopPageAudio(),
        onPlaybackBlockChange: () => this.h.draw(),
        onAccessLost: () => void this.recheckBookAccess(),
      });
    }
    this.setProgress(current);
    if (book.expiresAt) this.h.expires(book.expiresAt);
    const pending = this.h.pending.get(this.key);
    if (pending) this.inspect(pending, current);
    else if (offline) {
      if (reconcile(offline, current) === "retry") {
        this.h.pending.set(this.key, offline);
        await this.save(offline.body, offline);
      } else {
        this.notice = "阅读记录已有更新，已载入服务端的当前进度。";
      }
    } else if (current.revision === 0) await this.save({ pageIndex: 0, expectedRevision: 0 });
  }
  private async save(body: Save, prior?: Pending): Promise<void> {
    const doc = this.book;
    if (!doc || this.busy || !this.live()) return;
    this.busy = true;
    this.stop();
    this.h.draw();
    const p = prior ?? {
      ...this.h.subject,
      version: doc.versionId,
      body,
      key: crypto.randomUUID(),
    };
    try {
      await this.h.verify();
      if (!this.live()) return;
      this.h.pending.set(this.key, p);
      const current = await position(this.h.subject, doc, this.h.signal, {
        body: p.body,
        key: p.key,
        csrf: this.h.session.meta.csrfToken,
      });
      if (!this.live()) return;
      this.setProgress(current);
      this.settle(p, current);
      this.notice = body.toolDraft
        ? prior
          ? "原草稿提交已确认。"
          : "本页草稿已保存。"
        : "阅读进度已保存。";
    } catch (error) {
      if (!this.live()) return;
      if (error instanceof ReadingError && (error.status === 409 || error.uncertain)) {
        this.h.pending.set(this.key, p);
        this.retryReady = false;
        this.notice =
          error.status === 409 ? "阅读记录已有变化，请核对当前保存结果。" : error.message;
      } else if (error instanceof ReadingError && error.status === 422) {
        this.h.pending.delete(this.key);
        this.notice = error.message;
      } else {
        this.h.denied(error);
      }
    } finally {
      if (this.live()) {
        this.busy = false;
        this.h.draw();
      }
    }
  }
  private async recover(): Promise<void> {
    const pending = this.h.pending.get(this.key),
      doc = this.book;
    if (!pending || !doc || this.busy) return;
    if (this.retryReady) {
      await this.save(pending.body, pending);
      return;
    }
    this.busy = true;
    this.stop();
    this.h.draw();
    try {
      await this.h.verify();
      if (!this.live()) return;
      const current = await position(this.h.subject, doc, this.h.signal);
      if (this.live()) {
        this.setProgress(current);
        this.inspect(pending, current);
      }
    } catch (error) {
      if (this.live()) this.h.denied(error);
    } finally {
      if (this.live()) {
        this.busy = false;
        this.h.draw();
      }
    }
  }
  private async speak(page: Page): Promise<void> {
    if (this.audio.active || this.listening) {
      this.stopPageAudio();
      this.notice = "已停止朗读。";
      this.h.draw();
      return;
    }
    const doc = this.book;
    if (!doc || this.busy || !this.live() || this.followAlong?.blocksPlayback) return;
    const request = new AbortController();
    this.listening = request;
    const signal = AbortSignal.any([this.h.signal, request.signal]);
    this.notice = "正在读取本页配音…";
    this.h.draw();
    try {
      await this.h.verify();
      if (!this.live() || signal.aborted) return;
      const current = await position(this.h.subject, doc, signal);
      if (!this.live() || signal.aborted) return;
      if (current.revision !== this.progress?.revision) {
        this.setProgress(current);
        this.notice = "阅读进度已更新，请核对本页后再朗读。";
        return;
      }
      const clip = doc.assetRefs.find((a) => a.assetId === page.audioAssetId);
      if (!clip) throw new ReadingError("本页配音缺失。", 503);
      await this.audio.play(clip.url);
    } catch (error) {
      if (this.live() && !signal.aborted) this.h.denied(error);
    } finally {
      if (this.listening === request) {
        this.listening = null;
        if (this.live()) this.h.draw();
      }
    }
  }
  private async recheckBookAccess(): Promise<void> {
    const book = this.book;
    if (!book || !this.live()) return;
    try {
      await this.h.verify();
      if (this.live()) await position(this.h.subject, book, this.h.signal);
    } catch (error) {
      if (this.live()) this.h.denied(error);
    }
  }
  private changeReading(title: string, confirm: string, change: () => void): void {
    if (this.selected === "readAlong" && this.hasUnsavedRecording) {
      confirmAction(title, "未提交的录音会丢弃。已提交的跟读仍可回到原页核对。", confirm, change);
    } else change();
  }
  render(): DocumentFragment | null {
    const doc = this.book,
      p = this.progress,
      page = doc && p ? doc.pages[p.pageIndex] : null;
    if (!doc || !p || !page) return null;
    const selected = this.selected,
      saved = selected ? savedText(p, page.pageId, selected) : "";
    const key = selected ? this.h.buffer.key(doc.versionId, page.pageId, selected) : "";
    return reader({
      book: doc,
      page,
      back: this.h.back,
      selected,
      value: this.h.buffer.get(key, saved),
      saved,
      busy: this.busy,
      playing: this.audio.active || this.listening !== null,
      recording: this.followAlong?.blocksPlayback,
      followAlong:
        selected === "readAlong" && !this.busy ? this.followAlong?.show(page.pageId) : null,
      message: this.notice,
      pending: this.h.pending.has(this.key),
      retryLabel: this.retryReady ? "重试原保存" : "核对保存结果",
      turn: (index) => {
        if (index >= 0 && index < doc.pageCount) {
          this.changeReading("翻到另一页？", "翻页", () => {
            if (this.progress === p)
              void this.save({ pageIndex: index, expectedRevision: p.revision });
          });
        }
      },
      toggle: (t) => {
        this.changeReading("离开跟读工具？", "离开跟读", () => {
          this.stop();
          this.selected = t === this.selected ? null : t;
          this.notice = "";
          this.h.draw();
        });
      },
      speak: () => void this.speak(page),
      input: (value) => {
        if (!selected || !this.live() || this.progress !== p || this.selected !== selected) return;
        const draft = this.h.pending.get(this.key)?.body.toolDraft;
        const submitted =
          draft?.pageId === page.pageId && draft.tool === selected ? draft.text : saved;
        this.h.buffer.set(key, value, saved, submitted);
      },
      retry: () => void this.recover(),
      save: () => {
        if (!selected) return;
        const text = this.h.buffer.get(key, saved).trim().normalize("NFC");
        if (text === saved || [...text].length > 2000) return;
        confirmAction(
          "保存本页草稿",
          `《${doc.title}》第 ${page.pageIndex + 1} 页\n${text || "清空这项已保存的文字"}`,
          "确认保存",
          () => {
            if (this.live() && this.progress === p)
              void this.save({
                pageIndex: page.pageIndex,
                expectedRevision: p.revision,
                toolDraft: { pageId: page.pageId, tool: selected, text },
              });
          },
        );
      },
    });
  }
}
