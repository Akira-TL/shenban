import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/duotone/style.css";
import "@phosphor-icons/web/bold/style.css";
import "./style.css";
import "./overview-style.css";
import { AccountError } from "../account/api.ts";
import { parseChildSelection } from "../child-context/selection.ts";
import { childChoices, type ChildChoice } from "../recognition-profile/access.ts";
import {
  confirmGuardian,
  errorStatus,
  readGuardian,
  readScopedOverview,
  sameScope,
  type GuardianSession,
} from "./access.ts";
import { OverviewError } from "./api.ts";
import type { Overview, Range } from "./contracts.ts";
import {
  childPath,
  forgetChild,
  rememberChild,
  requestedChild,
  selectVisibleChild,
} from "./selection.ts";
import { OverviewView } from "./view.ts";

function currentPath(): string {
  return location.pathname + location.search;
}

class OverviewPage {
  private readonly view: OverviewView;
  private readonly channel =
    typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel("shenban.child-context");
  private readonly snapshots = new Map<Range, Overview>();
  private reference: Overview | undefined;
  private request: AbortController | null = null;
  private expiry: ReturnType<typeof setTimeout> | undefined;
  private session: GuardianSession | null = null;
  private children: readonly ChildChoice[] = [];
  private childId: string | null = null;
  private range: Range = 7;

  constructor() {
    this.view = new OverviewView(
      (childId) => this.select(childId),
      (range) => this.changeRange(range),
      () => void this.load(true),
    );
    window.addEventListener("popstate", () => void this.load());
    window.addEventListener("online", () => void this.load(true));
    window.addEventListener("offline", () => void this.load());
    window.addEventListener("pagehide", () => this.suspend(true));
    window.addEventListener("pageshow", (event) => {
      if (event.persisted && !this.request) void this.load(true);
    });
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) this.suspend(false);
      else void this.load(true);
    });
    this.channel?.addEventListener("message", (event: MessageEvent<unknown>) => {
      if (event.origin !== location.origin || !parseChildSelection(event.data)) return;
      this.suspend(true);
      void this.load(true);
    });
    void this.load();
  }

  private select(childId: string): void {
    if (childId === this.childId || !this.children.some((child) => child.childId === childId))
      return;
    history.pushState(null, "", childPath("/parent", childId));
    void this.load(false, true);
  }

  private changeRange(range: Range): void {
    if (!this.childId || range === this.range) return;
    this.range = range;
    this.view.setRange(range);
    void this.load();
  }

  private clearChild(): void {
    this.childId = null;
    this.reference = undefined;
    this.snapshots.clear();
    this.view.clearOverview();
    this.view.setChild(null);
  }

  private forget(): void {
    clearTimeout(this.expiry);
    this.session = null;
    this.children = [];
    this.clearChild();
    this.view.setDirectory([], false);
  }

  private suspend(forget: boolean): void {
    this.request?.abort();
    this.request = null;
    if (forget) this.forget();
    else {
      this.view.clearOverview();
      this.view.setChild(null);
      this.view.setDirectory([], false);
    }
    this.view.notice("正在核对账号和孩子资料…");
  }

  private bind(session: GuardianSession): void {
    if (session.deadline <= performance.now()) throw new AccountError("会话已到期。", 401);
    clearTimeout(this.expiry);
    this.session = session;
    this.expiry = setTimeout(
      () => {
        this.suspend(true);
        this.view.notice("会话已到期，请重新登录。", "account");
      },
      Math.min(session.deadline - performance.now(), 2_147_483_647),
    );
  }

  private failure(error: unknown, keepChild = false): void {
    const status = errorStatus(error);
    if (!keepChild) this.forget();
    if (status === 401) this.view.notice("请核对当前账号或重新登录。", "account");
    else if (status === 403) this.view.notice("当前账号没有可用的监护权限。", "account");
    else if (status === 409 && error instanceof AccountError)
      this.view.notice(error.message, "retry");
    else if (!navigator.onLine) this.view.notice("当前离线，联网后可重新读取。", "retry");
    else this.view.notice("暂时无法核对首页资料，请重新读取。", "retry");
  }

  private async denyChild(
    child: ChildChoice,
    session: GuardianSession,
    signal: AbortSignal,
    current: () => boolean,
  ): Promise<void> {
    forgetChild(session.sessionId, child.childId);
    this.clearChild();
    this.view.setDirectory([], false);
    this.view.notice("正在重新核对监护权限…");
    try {
      const verified = await confirmGuardian(session, signal);
      if (!current()) return;
      this.bind(verified);
      this.children = this.children.filter((choice) => choice.childId !== child.childId);
      this.view.setDirectory(this.children);
      this.view.notice("当前无法查看这个孩子的训练概览。", "retry");
    } catch (error) {
      if (current()) this.failure(error);
    }
  }

  private async load(refreshDirectory = false, publish = false): Promise<void> {
    if (document.hidden) return;
    this.request?.abort();
    const request = new AbortController();
    this.request = request;
    const { signal } = request;
    const requested = requestedChild(location.search);
    let path = currentPath();
    const current = () => this.request === request && !signal.aborted && path === currentPath();
    const range = this.range;
    if (requested !== this.childId) this.clearChild();
    else this.view.clearOverview();
    this.view.notice("正在核对账号和孩子资料…");

    let session: GuardianSession | null = null;
    let child: ChildChoice | undefined;
    try {
      session = await readGuardian(signal);
      if (!current()) return;
      if (this.session && !sameScope(this.session, session)) this.forget();
      if (!this.session || refreshDirectory || requested === null) {
        const choices = await childChoices(session.childIds, signal);
        session = await confirmGuardian(session, signal);
        if (!current()) return;
        this.children = choices;
      }
      this.bind(session);
      this.view.setDirectory(this.children);
      child = selectVisibleChild(this.children, requested, session.sessionId);
      if (!child) {
        this.clearChild();
        this.view.notice(
          requested === null ? "还没有可查看的孩子档案。" : "链接中的孩子无法核对，请重新选择。",
          this.children.length ? undefined : "retry",
        );
        return;
      }

      const home = childPath("/parent", child.childId);
      if (path !== home) {
        history.replaceState(null, "", home);
        path = currentPath();
      }
      this.childId = child.childId;
      this.view.setChild(child);
      this.view.notice("正在读取训练概览…");
      if (publish) {
        rememberChild(session.sessionId, child.childId);
        this.channel?.postMessage({ type: "child-selection", childId: child.childId });
      }
      const reply = await readScopedOverview(
        session,
        child.childId,
        range,
        this.reference,
        this.snapshots.get(range),
        signal,
      );
      if (!current()) return;
      this.bind(reply.session);
      rememberChild(reply.session.sessionId, child.childId);
      if (!reply.stale) {
        this.reference = reply.data;
        this.snapshots.set(range, reply.data);
      }
      this.view.showOverview(reply.data, range, reply.stale);
      this.view.notice(
        reply.stale ? "同步失败，正在显示该孩子在这一周期的旧数据。" : "",
        reply.stale ? "retry" : undefined,
      );
    } catch (error) {
      if (!current()) return;
      const status = errorStatus(error);
      if (
        child &&
        session &&
        !(error instanceof AccountError) &&
        [403, 404, 410].includes(status)
      ) {
        await this.denyChild(child, session, signal, current);
      } else {
        this.failure(error, !!child && error instanceof OverviewError && status !== 401);
      }
    } finally {
      if (this.request === request) this.request = null;
    }
  }
}

new OverviewPage();
