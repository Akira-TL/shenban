import { remainingOfflineTime } from "../child-context/offline-access.ts";
import type { AccessClock } from "../child-context/offline-access.ts";
import type { Asset, BookDetail, Progress } from "./api/types.ts";
import type { Pending, Route } from "./flow.ts";
import { path } from "./flow.ts";
import { action, el, notice, picture, top } from "./ui/dom.ts";

interface CachedPage {
  readonly text: string;
  readonly imageId: string;
}

interface CachedBook {
  readonly scope: string;
  readonly child: string;
  readonly actor: string;
  readonly version: string;
  readonly title: string;
  readonly pages: readonly CachedPage[];
  readonly urls: Map<string, string>;
  readonly loading: Set<string>;
  readonly deadline: AccessClock;
  revision: number;
  savedIndex: number;
  index: number;
  pending: Pending | null;
}

const maxCachedImages = 8;
const maxImageBytes = 2 * 1024 * 1024;

export class OfflineReading {
  private current: CachedBook | null = null;
  private timer = 0;

  constructor(private readonly expired: () => void) {}

  get unsynced(): boolean {
    return this.current?.pending != null;
  }

  clear(): void {
    if (this.current) for (const url of this.current.urls.values()) URL.revokeObjectURL(url);
    this.current = null;
    window.clearTimeout(this.timer);
  }

  private live(scope: string, version: string): CachedBook | null {
    const entry = this.current;
    if (!entry || entry.scope !== scope || entry.version !== version) return null;
    if (remainingOfflineTime(entry.deadline) > 0) return entry;
    this.clear();
    return null;
  }

  take(scope: string, version: string): Pending | null {
    const entry = this.live(scope, version);
    if (!entry) return null;
    const pending = entry.pending;
    entry.pending = null;
    return pending;
  }

  remember(scope: string, book: BookDetail, progress: Progress, deadline: AccessClock): void {
    const prior = this.live(scope, book.versionId);
    const urls = prior?.urls ?? new Map<string, string>();
    if (!prior) this.clear();
    this.current = {
      scope,
      child: progress.childId,
      actor: progress.actorId,
      version: book.versionId,
      title: book.title,
      pages: book.pages.map((page) => ({ text: page.text, imageId: page.imageAssetId })),
      urls,
      loading: new Set<string>(),
      deadline,
      revision: progress.revision,
      savedIndex: progress.pageIndex,
      index: progress.pageIndex,
      pending: null,
    };
    window.clearTimeout(this.timer);
    this.timer = window.setTimeout(
      () => {
        this.clear();
        this.expired();
      },
      Math.max(1, remainingOfflineTime(deadline)),
    );
  }

  async image(scope: string, progress: Progress, asset: Asset, signal: AbortSignal): Promise<void> {
    const entry = this.live(scope, progress.bookVersionId);
    if (!entry || entry.child !== progress.childId || entry.actor !== progress.actorId) return;
    entry.revision = progress.revision;
    entry.savedIndex = progress.pageIndex;
    entry.index = progress.pageIndex;
    if (
      !navigator.onLine ||
      asset.byteSize > maxImageBytes ||
      entry.urls.has(asset.assetId) ||
      entry.loading.has(asset.assetId)
    )
      return;
    entry.loading.add(asset.assetId);
    try {
      const response = await fetch(asset.url, {
        mode: "same-origin",
        credentials: "same-origin",
        redirect: "error",
        cache: "no-store",
        signal: AbortSignal.any([signal, AbortSignal.timeout(10000)]),
      });
      if (
        [401, 403, 410].includes(response.status) &&
        this.live(scope, progress.bookVersionId) === entry
      ) {
        this.clear();
        this.expired();
      }
      if (response.status !== 200 || response.headers.get("Content-Type") !== asset.mime) return;
      const blob = await response.blob();
      if (signal.aborted || this.live(scope, progress.bookVersionId) !== entry) return;
      if (blob.size !== asset.byteSize) return;
      if (entry.urls.size >= maxCachedImages) {
        const first = entry.urls.keys().next().value;
        if (first !== undefined) {
          URL.revokeObjectURL(entry.urls.get(first) ?? "");
          entry.urls.delete(first);
        }
      }
      entry.urls.set(asset.assetId, URL.createObjectURL(blob));
    } catch {
    } finally {
      entry.loading.delete(asset.assetId);
    }
  }

  render(scope: string, route: Route, change: () => void): DocumentFragment | null {
    if (route.mode !== "read" || route.version === null) return null;
    const entry = this.live(scope, route.version);
    if (!entry || entry.child !== route.child) return null;
    const index = entry.index;
    const page = entry.pages[index];
    if (!page) return null;
    const turn = (pageIndex: number) => {
      if (navigator.onLine || this.live(scope, entry.version) !== entry || !entry.pages[pageIndex])
        return;
      entry.index = pageIndex;
      entry.pending =
        pageIndex === entry.savedIndex
          ? null
          : {
              childId: entry.child,
              actorId: entry.actor,
              version: entry.version,
              body: { expectedRevision: entry.revision, pageIndex },
              key: crypto.randomUUID(),
            };
      change();
    };
    const frag = document.createDocumentFragment();
    frag.append(
      top(
        entry.title,
        path(route.fromMine ? "mine" : "catalog", entry.child, null, route.category),
      ),
    );
    frag.append(
      notice(entry.pending ? "当前离线，阅读位置待同步。" : "当前离线，正在阅读本次已载入的绘本。"),
    );
    const url = entry.urls.get(page.imageId);
    if (url) frag.append(picture(url, `第 ${index + 1} 页插画`, "illustration"));
    const story = el("section", undefined, "story");
    story.append(el("p", page.text));
    if (!url) story.append(notice("本页插画尚未下载。"));
    frag.append(story);
    const pager = el("nav", undefined, "pager");
    pager.setAttribute("aria-label", "离线翻页");
    const prev = action("上一页", () => turn(index - 1), "secondary", "caret-left");
    const next = action("下一页", () => turn(index + 1), "primary", "caret-right");
    prev.dataset.focus = "previous";
    next.dataset.focus = "next";
    prev.disabled = index === 0;
    next.disabled = index + 1 >= entry.pages.length;
    const count = el("strong", `${index + 1} / ${entry.pages.length}`);
    count.setAttribute("aria-live", "polite");
    pager.append(prev, count, next);
    frag.append(pager);
    return frag;
  }
}
