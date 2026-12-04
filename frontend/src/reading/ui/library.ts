import type { Book, ShelfBook } from "../api/types.ts";
import { categories, path } from "../flow.ts";
import { action, el, icon, link, notice, picture, top } from "./dom.ts";

interface Data {
  child: string;
  mine: boolean;
  category: string | null;
  books: readonly Book[];
  shelf: readonly ShelfBook[];
  cursor: string | null;
  busy: boolean;
  message: string;
  more: () => void;
  retry: () => void;
}
function card(
  child: string,
  version: string,
  title: string,
  cover: string | null,
  available: boolean,
  extra: string,
  category: string | null,
  mine: boolean,
): HTMLElement {
  const box = available
    ? link("", path("read", child, version, category, mine), "cover-card")
    : el("article", undefined, "cover-card locked");
  if (cover && available)
    box.append(picture(`/api/v1/contents/${version}/assets/${cover}`, `${title}封面`, "cover"));
  box.append(el("strong", title));
  if (extra) box.append(el("small", extra));
  return box;
}
export function library(data: Data): DocumentFragment {
  const { child, mine, category } = data,
    frag = document.createDocumentFragment();
  frag.append(
    top(
      mine ? "我的书架" : "绘本书架",
      mine
        ? path("catalog", child, null, category)
        : "/?" + new URLSearchParams({ childId: child }),
      mine
        ? undefined
        : link("我的书架", path("mine", child, null, category), "shelf-link", "books"),
    ),
  );
  const first = data.books.find((b) => b.available);
  if (!mine) {
    const hero = first
      ? link("", path("read", child, first.versionId, category), "hero")
      : el("section", undefined, "hero");
    const words = el("div", undefined, "hero-copy");
    words.append(el("h2", "和星星一起读绘本"));
    if (first) words.append(el("p", first.title));
    const artwork = first?.coverAssetId
      ? picture(
          `/api/v1/contents/${first.versionId}/assets/${first.coverAssetId}`,
          "",
          "hero-cover",
        )
      : picture("/assets/brand/companion.png", "", "hero-mascot");
    artwork.setAttribute("aria-hidden", "true");
    hero.append(artwork, words);
    frag.append(hero);
    const nav = el("nav", undefined, "categories");
    nav.setAttribute("aria-label", "绘本分类");
    const labels = {
      生活: "生活故事",
      动物: "动物冒险",
      情绪: "情绪管理",
      童话: "童话世界",
    };
    const glyphs = ["house-line", "paw-print", "leaf", "castle-turret"];
    categories.forEach((c, i) => {
      const a = link(labels[c], path("catalog", child, null, c), "category");
      a.dataset.focus = "category-" + i;
      a.prepend(icon(glyphs[i] ?? "book"));
      if (category === c) a.setAttribute("aria-current", "true");
      nav.append(a);
    });
    frag.append(nav);
  }
  const heading = el("div", undefined, "list-title");
  heading.append(el("h2", mine ? "最近阅读" : category ? category + "绘本" : "可读绘本"));
  if (!mine && category) heading.append(link("全部绘本", path("catalog", child), "subtle"));
  frag.append(heading);
  const grid = el("div", undefined, "book-grid");
  if (mine)
    for (const b of data.shelf) {
      grid.append(
        card(
          child,
          b.bookVersionId,
          b.title ?? "已读绘本",
          b.coverAssetId,
          b.status === "available",
          b.reason ?? `读到第 ${b.pageIndex + 1} 页，共 ${b.pageCount} 页`,
          category,
          true,
        ),
      );
    }
  else
    for (const b of data.books) {
      grid.append(
        card(
          child,
          b.versionId,
          b.title,
          b.coverAssetId,
          b.available,
          b.available ? `${b.category} · ${b.pageCount} 页` : "插画或配音暂不可用",
          category,
          false,
        ),
      );
    }
  if (grid.childElementCount) frag.append(grid);
  else if (!data.message && !data.busy) {
    const empty = el("section", undefined, "empty");
    empty.append(
      icon("books"),
      el("h3", mine ? "还没有阅读记录" : "暂时没有绘本"),
      el(
        "p",
        mine
          ? "打开绘本后，可以在这里继续阅读。"
          : category
            ? "这个分类暂时没有已上架的绘本。"
            : "这里会展示已审核并获准使用的绘本。",
      ),
    );
    if (mine || category) empty.append(link("去看全部绘本", path("catalog", child), "secondary"));
    frag.append(empty);
  }
  if (data.message) {
    frag.append(notice(data.message), action("重试", data.retry, "secondary", "arrow-clockwise"));
  }
  if (!mine && !data.busy && !data.message && data.books.some((book) => !book.available)) {
    const retryAssets = action("重新读取资源", data.retry, "secondary", "arrow-clockwise");
    retryAssets.dataset.focus = "retry-assets";
    frag.append(retryAssets);
  }
  if (data.busy) frag.append(notice("正在读取绘本…"));
  if (data.cursor && !data.busy && !data.message)
    frag.append(action("加载更多", data.more, "secondary"));
  if (!mine && first)
    frag.append(
      link(
        "开始阅读",
        path("read", child, first.versionId, category),
        "primary start",
        "book-open",
      ),
    );
  return frag;
}
