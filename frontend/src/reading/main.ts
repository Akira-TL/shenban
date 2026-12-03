import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/duotone/style.css";
import "./styles.css";
import { AccountError } from "../account/api.ts";
import type { IdentityResponse } from "../account/contracts.ts";
import { listChildren } from "../children/api.ts";
import { watchOfflineInvalidation } from "../child-context/offline-access.ts";
import { parseChildSelection } from "../child-context/selection.ts";
import { isUuid } from "../member-invitations/primitives.ts";
import { ReadingError, shelf } from "./api/client.ts";
import { activeChild, session } from "./api/session.ts";
import { DraftBuffer, locationRoute, path } from "./flow.ts";
import type { Pending, Route } from "./flow.ts";
import { LibraryList } from "./list.ts";
import { OfflineReading } from "./offline.ts";
import { BookReader } from "./reader.ts";
import { action, confirmAction, el, link, notice } from "./ui/dom.ts";
import { library } from "./ui/library.ts";

const node = document.querySelector<HTMLElement>("#reading-root");
if (!node) throw new Error("缺少绘本入口");

class ReadingApp {
  private readonly root: HTMLElement;
  private request = new AbortController();
  private buffer = new DraftBuffer();
  private pending = new Map<string, Pending>();
  private readonly offline = new OfflineReading(() => {
    if (!navigator.onLine) {
      this.clearPrivate();
      if (!document.hidden) void this.load();
    }
  });
  private scope = "";
  private route: Route | null = null;
  private book: BookReader | null = null;
  private list: LibraryList | null = null;
  private identity: IdentityResponse | null = null;
  private message = "正在核对阅读资格…";
  private choices: { id: string; name: string }[] = [];
  private settled = false;
  private href = location.href;
  private timer = 0;
  private deadline = Infinity;
  constructor(root: HTMLElement) {
    this.root = root;
    root.addEventListener("click", (e) => {
      if (
        !(e instanceof MouseEvent) ||
        e.defaultPrevented ||
        e.button !== 0 ||
        e.metaKey ||
        e.ctrlKey ||
        e.shiftKey ||
        e.altKey
      )
        return;
      const a = e.target instanceof Element ? e.target.closest("a") : null;
      if (!(a instanceof HTMLAnchorElement) || a.origin !== location.origin) return;
      if (a.pathname !== "/books" && a.pathname !== "/books/read") return;
      e.preventDefault();
      this.navigate(a.href);
    });
    window.addEventListener("popstate", () => {
      const next = location.href;
      if (this.hasUnsavedBook() && next !== this.href) {
        history.pushState(null, "", this.href);
        this.navigate(next);
        return;
      }
      void this.load();
    });
    window.addEventListener("beforeunload", (e) => {
      if (
        this.buffer.dirty ||
        this.pending.size ||
        this.offline.unsynced ||
        this.book?.hasUnsavedRecording
      ) {
        e.preventDefault();
        e.returnValue = "";
      }
    });
    window.addEventListener("pagehide", () => this.suspend());
    window.addEventListener("pageshow", () => {
      if (!document.hidden && this.request.signal.aborted) void this.load();
    });
    window.addEventListener("focus", () => {
      if (this.settled && !document.hidden && !document.querySelector("dialog[open]"))
        void this.load();
    });
    window.addEventListener("offline", () => void this.load());
    window.addEventListener("online", () => void this.load());
    watchOfflineInvalidation((childId) => {
      if (childId && childId !== this.route?.child && !this.scope.endsWith(`/${childId}`)) return;
      this.suspend();
      this.clearPrivate();
      if (!document.hidden) void this.load();
    });
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) this.suspend();
      else void this.load();
    });
    try {
      const channel = new BroadcastChannel("shenban.child-context");
      channel.addEventListener("message", (event: MessageEvent<unknown>) => {
        const v = parseChildSelection(event.data);
        if (!v || event.origin !== location.origin) return;
        this.suspend();
        this.clearPrivate();
        history.replaceState(null, "", path("catalog", isUuid(v.childId) ? v.childId : null));
        if (!document.hidden) void this.load();
      });
      window.addEventListener("pagehide", (e) => {
        if (!e.persisted) channel.close();
      });
    } catch {}
    if (!document.hidden) void this.load();
  }
  private navigate(next: string): void {
    const target = locationRoute(new URL(next, location.href));
    if (
      this.route?.mode === "catalog" &&
      target?.mode === "catalog" &&
      target.child === this.route.child &&
      this.identity &&
      target.child
    ) {
      if (target.category !== this.route.category)
        void this.filter(target, this.identity, target.child);
      return;
    }
    const run = () => {
      history.pushState(null, "", next);
      void this.load();
    };
    if (this.hasUnsavedBook() && next !== this.href) {
      this.book?.stopPageAudio();
      confirmAction(
        "离开这本书？",
        this.book?.hasUnsavedRecording
          ? "未提交的录音会丢弃。未保存的文字暂留在本次阅读中。"
          : "未保存的文字暂留在本次阅读中。关闭或刷新页面会丢失。",
        "离开绘本",
        run,
      );
    } else run();
  }
  private hasUnsavedBook(): boolean {
    const version = this.route?.version;
    return Boolean(this.book?.hasUnsavedRecording || (version && this.buffer.hasBook(version)));
  }
  private async filter(route: Route, identity: IdentityResponse, child: string): Promise<void> {
    this.request.abort();
    this.request = new AbortController();
    const signal = this.request.signal;
    this.route = route;
    history.replaceState(null, "", path("catalog", child, null, route.category));
    this.href = location.href;
    const subject = { childId: child, actorId: identity.data.userId };
    const list = new LibraryList(
      subject,
      false,
      route.category,
      signal,
      () => this.draw(),
      (e) => this.fail(e),
    );
    this.list = list;
    list.busy = true;
    this.draw();
    try {
      const current = await session(signal);
      if (signal.aborted) return;
      if (
        current.meta.sessionId !== identity.meta.sessionId ||
        current.data.userId !== subject.actorId
      )
        throw new ReadingError("阅读账号已经更换，请重新进入。", 401);
      await shelf(subject, null, signal, 1);
      if (signal.aborted) return;
      list.busy = false;
      await list.load();
    } catch (error) {
      if (!signal.aborted) this.fail(error);
    }
  }
  private clearPrivate(): void {
    this.buffer.clear();
    this.pending.clear();
    this.offline.clear();
    this.scope = "";
  }
  private suspend(): void {
    this.request.abort();
    this.book?.stop();
    this.book = null;
    this.list = null;
    this.identity = null;
    this.choices = [];
    this.settled = false;
    window.clearTimeout(this.timer);
    this.deadline = Infinity;
    document.querySelectorAll("dialog[open]").forEach((d) => {
      if (d instanceof HTMLDialogElement) d.close();
    });
    this.message = "正在核对阅读资格…";
    this.root.replaceChildren(notice(this.message));
  }
  private fail(error: unknown): void {
    const lost = error instanceof ReadingError || error instanceof AccountError ? error.status : 0;
    if ([401, 403].includes(lost) || (lost === 404 && !this.route?.version)) this.clearPrivate();
    else if ((lost === 404 || lost === 410) && this.route?.version) {
      this.buffer.dropBook(this.route.version);
      for (const [key, value] of this.pending)
        if (value.version === this.route.version) this.pending.delete(key);
      this.offline.clear();
    }
    this.suspend();
    this.settled = true;
    this.message = error instanceof Error ? error.message : "绘本暂时无法读取，请重试。";
    this.draw();
  }
  private expire(at: string, server: string): void {
    const target = Date.now() + Date.parse(at) - Date.parse(server);
    if (target >= this.deadline) return;
    this.deadline = target;
    window.clearTimeout(this.timer);
    this.timer = window.setTimeout(
      () => {
        if (!document.hidden) void this.load();
      },
      Math.max(1, Math.min(target - Date.now(), 2147483647)),
    );
  }
  private async selectChildren(signal: AbortSignal): Promise<void> {
    const seen = new Set<string>(),
      cursors = new Set<string>();
    let cursor: string | null = null;
    do {
      const r = await listChildren("", cursor, signal);
      if (signal.aborted) return;
      for (const c of r.data) {
        if (!isUuid(c.childId) || seen.has(c.childId))
          throw new ReadingError("儿童名单位置不一致，请重试。");
        this.choices.push({ id: c.childId, name: c.nickname });
        seen.add(c.childId);
      }
      cursor = r.meta.nextCursor ?? null;
      if (cursor && cursors.has(cursor)) throw new ReadingError("儿童名单分页位置重复。");
      if (cursor) cursors.add(cursor);
    } while (cursor);
    this.message = this.choices.length ? "选择要进入书架的儿童。" : "当前没有可选择的儿童。";
  }
  private async load(): Promise<void> {
    this.suspend();
    this.request = new AbortController();
    const signal = this.request.signal;
    this.href = location.href;
    const r = locationRoute(new URL(this.href));
    this.route = r;
    if (!r) {
      this.fail(new ReadingError("绘本链接无效，请从儿童入口重新打开。"));
      return;
    }
    if (document.hidden) return;
    if (!navigator.onLine) {
      this.settled = true;
      this.message = "没有本次已载入且仍有阅读许可的绘本，请联网重试。";
      this.draw();
      return;
    }
    try {
      const s = await session(signal);
      if (signal.aborted) return;
      const bound = await activeChild(s, signal);
      if (signal.aborted) return;
      if (bound && r.child && bound !== r.child)
        throw new ReadingError("这个链接不属于当前儿童。", 403);
      const child =
        bound ??
        r.child ??
        (s.data.guardianChildIds.length === 1 ? s.data.guardianChildIds[0] : null);
      if (!child) {
        this.clearPrivate();
        if (!s.data.roles.includes("guardian"))
          throw new ReadingError("当前账号没有儿童阅读资格。", 403);
        await this.selectChildren(signal);
        if (signal.aborted) return;
        const current = await session(signal);
        if (signal.aborted) return;
        if (current.meta.sessionId !== s.meta.sessionId || current.data.userId !== s.data.userId)
          throw new ReadingError("选择儿童时账号已更换，请重新进入。", 401);
        this.settled = true;
        this.draw();
        return;
      }
      if (!isUuid(child)) throw new ReadingError("儿童标识无效。");
      r.child = child;
      const canonical = path(r.mode, child, r.version, r.category, r.fromMine);
      history.replaceState(null, "", canonical);
      this.href = location.href;
      const scope = [s.meta.sessionId, s.data.userId, child].join("/");
      if (this.scope !== scope) {
        this.clearPrivate();
        this.scope = scope;
      }
      this.buffer.bind(s.meta.sessionId, s.data.userId, child);
      const subject = { childId: child, actorId: s.data.userId };
      const verify = async () => {
        const current = await session(signal);
        signal.throwIfAborted();
        if (current.data.userId !== s.data.userId || current.meta.sessionId !== s.meta.sessionId)
          throw new ReadingError("阅读账号已经更换，请重新进入。", 401);
      };
      this.identity = s;
      this.expire(s.meta.sessionExpiresAt, s.meta.serverTime);
      if (r.mode === "read" && r.version) {
        const instance = new BookReader({
          subject,
          session: s,
          signal,
          version: r.version,
          back: path(r.fromMine ? "mine" : "catalog", child, null, r.category),
          buffer: this.buffer,
          pending: this.pending,
          offline: this.offline,
          draw: () => this.draw(),
          denied: (e) => this.fail(e),
          verify,
          expires: (at) => this.expire(at, s.meta.serverTime),
        });
        this.book = instance;
        await instance.open();
      } else {
        if (r.mode === "catalog") await shelf(subject, null, signal, 1);
        if (signal.aborted) return;
        this.list = new LibraryList(
          subject,
          r.mode === "mine",
          r.category,
          signal,
          () => this.draw(),
          (e) => this.fail(e),
        );
        await this.list.load();
      }
      if (signal.aborted) return;
      await verify();
      if (signal.aborted) return;
      this.settled = true;
      this.message = "";
      this.draw();
    } catch (error) {
      if (!signal.aborted) this.fail(error);
    }
  }
  private draw(): void {
    if (document.hidden || !this.settled) return;
    const r = this.route,
      active = document.activeElement;
    const focus = active instanceof HTMLElement ? active.dataset.focus : undefined;
    const content =
      !navigator.onLine && r
        ? this.offline.render(this.scope, r, () => this.draw())
        : this.book?.render();
    if (content) this.root.replaceChildren(content);
    else if (this.list && r?.child) {
      const l = this.list;
      this.root.replaceChildren(
        library({
          child: r.child,
          mine: r.mode === "mine",
          category: r.category,
          books: l.books,
          shelf: l.shelf,
          cursor: l.cursor,
          busy: l.busy,
          message: l.message,
          more: () => void l.load(),
          retry: () => void this.load(),
        }),
      );
    } else {
      const pane = el("section", undefined, "entry");
      pane.append(el("h1", "绘本书架"), notice(this.message));
      for (const c of this.choices)
        pane.append(link(c.name, path("catalog", c.id), "secondary", "user"));
      if (this.settled)
        pane.append(
          action("重新读取", () => void this.load(), "secondary"),
          link("返回书架", path("catalog", r?.child ?? null), "secondary"),
          link("账号", "/account", "subtle"),
        );
      this.root.replaceChildren(pane);
    }
    if (focus)
      this.root
        .querySelector<HTMLElement>(`[data-focus="${CSS.escape(focus)}"]`)
        ?.focus({ preventScroll: true });
    document.title =
      (r?.mode === "read" ? "绘本阅读" : r?.mode === "mine" ? "我的书架" : "绘本书架") + " · 声伴";
  }
}
new ReadingApp(node);
