import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/duotone/style.css";
import "@phosphor-icons/web/bold/style.css";
import "./style.css";
import { AccountError } from "../account/api.ts";
import { parseChildSelection } from "../child-context/selection.ts";
import {
  confirmGuardian,
  errorStatus,
  readGuardian,
  sameScope,
  type GuardianSession,
} from "../parent-overview/access.ts";
import { rememberChild, requestedChild, selectVisibleChild } from "../parent-overview/selection.ts";
import { childChoices, type ChildChoice } from "../recognition-profile/access.ts";
import { readScopedTrends, TrendsError } from "./api.ts";
import { datesFromSearch, validateDates, type Preset, type Range } from "./dates.ts";
import { TrendsView } from "./view.ts";

class TrendsPage {
  private readonly view: TrendsView;
  private readonly channel =
    typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel("shenban.child-context");
  private range: Range | null = { kind: "7d" };
  private children: readonly ChildChoice[] = [];
  private session: GuardianSession | null = null;
  private request: AbortController | null = null;
  private expiry: ReturnType<typeof setTimeout> | undefined;

  constructor() {
    this.view = new TrendsView({
      select: (childId) => this.selectChild(childId),
      preset: (range) => this.preset(range),
      custom: () =>
        this.view.openCustom(this.range?.kind === "custom" ? this.range : undefined, true),
      submit: (start, end) => this.custom(start, end),
      cancel: () => (this.range === null ? this.preset("7d") : this.view.closeCustom(true)),
      refresh: () => void this.load(),
    });
    window.addEventListener("popstate", () => {
      this.clearAccess();
      this.readEntry();
      void this.load();
    });
    window.addEventListener("online", () => void this.load());
    window.addEventListener("offline", () => this.suspend("当前离线，联网后可重新读取。"));
    window.addEventListener("pagehide", () => this.suspend());
    window.addEventListener("pageshow", (event) => {
      if (event.persisted && !this.request) void this.load();
    });
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) this.suspend();
      else void this.load();
    });
    this.channel?.addEventListener("message", (event: MessageEvent<unknown>) => {
      if (event.origin !== location.origin || !parseChildSelection(event.data)) return;
      this.suspend();
      void this.load();
    });
    this.readEntry();
    void this.load();
  }

  private readEntry(): void {
    const dates = datesFromSearch(location.search);
    this.range = dates.range;
    this.view.setLinks(requestedChild(location.search) ?? null, this.range);
    this.view.clear(true);
    this.view.setRange(this.range?.kind ?? "custom");
    this.view.closeCustom();
    if (dates.issue) {
      this.view.openCustom(dates);
      this.view.dateIssue(dates.issue);
    }
  }

  private selectChild(childId: string): void {
    if (
      childId === requestedChild(location.search) ||
      !this.children.some((child) => child.childId === childId)
    )
      return;
    const url = new URL(location.href);
    url.searchParams.set("childId", childId);
    url.searchParams.delete("start");
    url.searchParams.delete("end");
    history.pushState(null, "", url);
    this.readEntry();
    void this.load(true);
  }

  private replaceDates(range: Range): void {
    const url = new URL(location.href);
    if (range.kind === "custom") {
      url.searchParams.set("start", range.start);
      url.searchParams.set("end", range.end);
    } else {
      url.searchParams.delete("start");
      url.searchParams.delete("end");
    }
    history.replaceState(history.state, "", url);
    this.range = range;
    this.view.setRange(range.kind);
  }

  private preset(kind: Preset): void {
    this.view.closeCustom();
    if (this.range?.kind === kind) return;
    this.replaceDates({ kind });
    void this.load();
  }

  private custom(start: string, end: string): void {
    const issue = validateDates(start, end);
    this.view.dateIssue(issue, true);
    if (issue) return;
    this.replaceDates({ kind: "custom", start, end });
    void this.load();
  }

  private clearAccess(): void {
    this.children = [];
    this.view.setDirectory([], null);
    this.view.clear(true);
  }

  private suspend(message = "正在核对账号和孩子资料…"): void {
    this.request?.abort();
    this.request = null;
    clearTimeout(this.expiry);
    this.clearAccess();
    this.view.loading(false);
    this.view.notice(message);
  }

  private bind(session: GuardianSession): void {
    const delay = session.deadline - performance.now();
    if (!(delay > 0)) throw new AccountError("会话已到期。", 401);
    clearTimeout(this.expiry);
    this.session = session;
    this.expiry = setTimeout(
      () => {
        this.suspend();
        this.session = null;
        this.readEntry();
        this.view.notice("会话已到期，请重新登录。", true);
      },
      Math.min(delay, 2_147_483_647),
    );
  }

  private failure(error: unknown): void {
    this.view.clear();
    const status = error instanceof TrendsError ? error.status : errorStatus(error);
    if (status === 401 || (status === 403 && error instanceof AccountError) || status === 409) {
      this.clearAccess();
      this.session = null;
      clearTimeout(this.expiry);
      this.readEntry();
      this.view.notice(
        status === 409 ? "监护权限已变化，请刷新后核对。" : "请核对当前监护人账号。",
        status !== 409,
      );
    } else if (status === 403 || status === 404 || status === 410) {
      this.view.notice("当前无法查看这个孩子的成长趋势。");
    } else if (error instanceof TrendsError && status === 422 && this.range?.kind === "custom") {
      const rejected = this.range;
      this.range = null;
      this.view.setLinks(requestedChild(location.search) ?? null, this.range);
      this.view.openCustom(rejected);
      this.view.dateIssue({ field: "both", message: "此日期范围无法查询，请调整起止日期后重试。" });
      this.view.notice("");
    } else {
      this.view.notice(
        navigator.onLine ? "暂时无法读取成长趋势，请刷新重试。" : "当前离线，联网后可重新读取。",
      );
    }
  }

  private async load(publish = false): Promise<void> {
    if (document.hidden) return;
    if (!navigator.onLine) {
      this.suspend("当前离线，联网后可重新读取。");
      return;
    }
    this.request?.abort();
    const request = new AbortController();
    this.request = request;
    const { signal } = request;
    let url = location.href;
    const current = () =>
      this.request === request && !signal.aborted && !document.hidden && location.href === url;
    const requested = requestedChild(location.search);
    this.view.setLinks(requested ?? null, this.range);
    this.view.clear();
    this.view.loading(true);
    this.view.notice("正在核对账号和孩子资料…");

    try {
      const initial = await readGuardian(signal);
      if (!current()) return;
      if (this.session && !sameScope(this.session, initial)) {
        this.clearAccess();
        this.readEntry();
      }
      const choices = await childChoices(initial.childIds, signal);
      const session = await confirmGuardian(initial, signal);
      if (!current()) return;
      this.bind(session);
      this.children = choices;
      const child = selectVisibleChild(choices, requested, session.sessionId);
      const childId = child?.childId ?? null;
      this.view.setDirectory(choices, childId);
      if (!childId) {
        this.view.notice(
          requested === null ? "还没有可查看的孩子档案。" : "链接中的孩子无法核对，请重新选择。",
        );
        return;
      }

      const scopedUrl = new URL(url);
      if (scopedUrl.searchParams.get("childId") !== childId) {
        scopedUrl.searchParams.set("childId", childId);
        history.replaceState(history.state, "", scopedUrl);
        url = location.href;
      }
      this.view.setLinks(childId, this.range);
      rememberChild(session.sessionId, childId);
      if (publish) this.channel?.postMessage({ type: "child-selection", childId });
      if (this.range === null) {
        this.view.notice("请核对起止日期后查询。");
        return;
      }

      this.view.notice("正在读取成长趋势…");
      const result = await readScopedTrends(session, childId, this.range, signal);
      if (!current()) return;
      this.bind(result.session);
      this.view.show(result.data);
      this.view.notice("");
    } catch (error) {
      if (current()) this.failure(error);
    } finally {
      if (this.request === request) {
        this.request = null;
        this.view.loading(false);
      }
    }
  }
}

new TrendsPage();
