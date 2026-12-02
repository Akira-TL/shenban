import { catalog, shelf, ReadingError } from "./api/client.ts";
import type { Book, ShelfBook, Subject } from "./api/types.ts";

export class LibraryList {
  books: Book[] = [];
  shelf: ShelfBook[] = [];
  cursor: string | null = null;
  busy = false;
  message = "";
  private seen = new Set<string>();
  private cursors = new Set<string>();
  constructor(
    private readonly subject: Subject,
    private readonly mine: boolean,
    private readonly category: string | null,
    private readonly signal: AbortSignal,
    private readonly changed: () => void,
    private readonly lost: (error: unknown) => void,
  ) {}
  async load(): Promise<void> {
    if (this.busy || this.signal.aborted) return;
    const cursor = this.cursor;
    this.busy = true;
    this.message = "";
    this.changed();
    try {
      if (this.mine) {
        const r = await shelf(this.subject, cursor, this.signal);
        if (this.signal.aborted) return;
        this.append(
          r.data.map((b) => b.bookVersionId),
          r.meta.nextCursor,
        );
        this.shelf.push(...r.data);
      } else {
        const r = await catalog(this.category, cursor, this.signal);
        if (this.signal.aborted) return;
        this.append(
          r.data.map((b) => b.versionId),
          r.meta.nextCursor,
        );
        this.books.push(...r.data);
      }
    } catch (e) {
      if (this.signal.aborted) return;
      if (e instanceof ReadingError && [401, 403, 404].includes(e.status)) {
        this.lost(e);
        return;
      }
      this.message = e instanceof Error ? e.message : "绘本读取失败，请重试。";
    } finally {
      if (!this.signal.aborted) {
        this.busy = false;
        this.changed();
      }
    }
  }
  private append(ids: readonly string[], next: string | null): void {
    if (ids.some((id) => this.seen.has(id)) || (next !== null && this.cursors.has(next)))
      throw new ReadingError("书单分页含重复位置或版本，请重新打开书架。");
    ids.forEach((id) => this.seen.add(id));
    if (next) this.cursors.add(next);
    this.cursor = next;
  }
}
