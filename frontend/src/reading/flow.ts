import { isUuid } from "../member-invitations/primitives.ts";
import type { Progress, Save, Tool } from "./api/types.ts";

export const categories = ["生活", "动物", "情绪", "童话"] as const;
export type Mode = "catalog" | "mine" | "read";
export interface Route {
  mode: Mode;
  child: string | null;
  version: string | null;
  category: string | null;
  fromMine: boolean;
}
export function locationRoute(url: URL): Route | null {
  if (!["/books", "/books/read"].includes(url.pathname)) return null;
  const q = url.searchParams;
  if (
    [...q.keys()].some(
      (k) =>
        !["childId", "versionId", "category", "view", "from"].includes(k) ||
        q.getAll(k).length !== 1,
    )
  )
    return null;
  const child = q.get("childId"),
    version = q.get("versionId"),
    category = q.get("category"),
    view = q.get("view"),
    from = q.get("from");
  if (
    (child !== null && !isUuid(child)) ||
    (category !== null && !categories.some((c) => c === category))
  )
    return null;
  if (url.pathname === "/books/read") {
    if (!isUuid(version) || !isUuid(child) || view !== null || (from !== null && from !== "mine"))
      return null;
    return {
      mode: "read",
      child: child.toLowerCase(),
      version: version.toLowerCase(),
      category,
      fromMine: from === "mine",
    };
  }
  if (version !== null || from !== null || (view !== null && view !== "mine")) return null;
  return {
    mode: view === "mine" ? "mine" : "catalog",
    child: child?.toLowerCase() ?? null,
    category,
    version: null,
    fromMine: false,
  };
}
export function path(
  mode: Mode,
  child: string | null,
  version: string | null = null,
  category: string | null = null,
  mine = false,
): string {
  const q = new URLSearchParams();
  if (child) q.set("childId", child);
  if (mode === "read" && version) q.set("versionId", version);
  if (mode === "mine") q.set("view", "mine");
  if (category) q.set("category", category);
  if (mode === "read" && mine) q.set("from", "mine");
  return (mode === "read" ? "/books/read" : "/books") + (q.size ? "?" + q : "");
}

export class DraftBuffer {
  private owner = "";
  private values = new Map<string, string>();
  get dirty(): boolean {
    return this.values.size > 0;
  }
  bind(session: string, actor: string, child: string): void {
    const owner = [session, actor, child].join("/");
    if (owner !== this.owner) {
      this.clear();
      this.owner = owner;
    }
  }
  clear(): void {
    this.owner = "";
    this.values.clear();
  }
  hasBook(version: string): boolean {
    return [...this.values.keys()].some((k) => k.startsWith(version + "/"));
  }
  dropBook(version: string): void {
    for (const key of this.values.keys())
      if (key.startsWith(version + "/")) this.values.delete(key);
  }
  key(version: string, page: string, tool: Tool): string {
    return [version, page, tool].join("/");
  }
  get(key: string, saved: string): string {
    return this.values.get(key) ?? saved;
  }
  set(key: string, value: string, saved: string, submitted = saved): void {
    const text = value.normalize("NFC").trim();
    if (text === saved && text === submitted) this.values.delete(key);
    else this.values.set(key, value);
  }
  forget(key: string): void {
    this.values.delete(key);
  }
}
export function savedText(progress: Progress, pageId: string, tool: Tool): string {
  return (
    progress.toolDraft?.entries.find((e) => e.pageId === pageId && e.tool === tool)?.text ?? ""
  );
}
export interface Pending {
  actorId: string;
  childId: string;
  version: string;
  body: Save;
  key: string;
}
export function reconcile(pending: Pending, current: Progress): "observed" | "retry" | "conflict" {
  const b = pending.body;
  if (
    current.bookVersionId !== pending.version ||
    current.actorId !== pending.actorId ||
    current.childId !== pending.childId
  )
    return "conflict";
  if (current.revision === b.expectedRevision) return "retry";
  if (current.revision !== b.expectedRevision + 1 || current.pageIndex !== b.pageIndex)
    return "conflict";
  if (b.toolDraft && savedText(current, b.toolDraft.pageId, b.toolDraft.tool) !== b.toolDraft.text)
    return "conflict";
  return "observed";
}
export type AudioPort = EventTarget &
  Pick<HTMLAudioElement, "src" | "preload" | "play" | "pause" | "removeAttribute" | "load">;
export class PageAudio {
  private playing: AudioPort | null = null;
  private events: AbortController | null = null;
  private epoch = 0;
  private readonly notify: (message: string) => void;
  private readonly create: () => AudioPort;
  constructor(notify: (message: string) => void, create: () => AudioPort = () => new Audio()) {
    this.notify = notify;
    this.create = create;
  }
  get active(): boolean {
    return this.playing !== null;
  }
  stop(): void {
    this.epoch++;
    this.events?.abort();
    this.events = null;
    if (this.playing) {
      const a = this.playing;
      this.playing = null;
      a.pause();
      a.removeAttribute("src");
      a.load();
    }
  }
  async play(url: string): Promise<void> {
    this.stop();
    const e = this.epoch;
    const a = this.create();
    this.playing = a;
    const finish = (msg: string) => {
      if (e !== this.epoch) return;
      this.stop();
      this.notify(msg);
    };
    this.events = new AbortController();
    a.addEventListener("ended", () => finish("本页朗读结束。"), { signal: this.events.signal });
    a.addEventListener("error", () => finish("本页配音暂不可播放，请重新读取绘本。"), {
      signal: this.events.signal,
    });
    a.preload = "none";
    a.src = url;
    try {
      await a.play();
      if (e === this.epoch) this.notify("正在朗读本页。");
    } catch {
      finish("本页朗读未能开始，请重试。");
    }
  }
}
