import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/duotone/style.css";
import "@phosphor-icons/web/bold/style.css";
import "../parent-trends/chart.css";
import "./style.css";
import { watchOfflineInvalidation } from "../child-context/offline-access.ts";
import { parseChildSelection } from "../child-context/selection.ts";
import {
  confirmGuardian,
  errorStatus,
  readGuardian,
  type GuardianSession,
} from "../parent-overview/access.ts";
import type { Period } from "../parent-overview/contracts.ts";
import {
  forgetChild,
  rememberChild,
  requestedChild,
  selectVisibleChild,
} from "../parent-overview/selection.ts";
import { TrendsError } from "../parent-trends/api.ts";
import { childChoices, type ChildChoice } from "../recognition-profile/access.ts";
import {
  accessDenied,
  AnalysisError,
  audioLabels,
  readAnalysis,
  readAnalysisTrends,
  type ExampleClip,
} from "./api.ts";
import { AnalysisAudio } from "./audio.ts";
import { prefilledDates, prefilledVersion, type AnalysisDates } from "./contracts.ts";
import { AnalysisView, type NoticeAction } from "./view.ts";

const checking = "正在核对账号和孩子资料…";
const expired = "会话已失效，请重新登录。";
const offline = "当前离线，联网后可重新读取。";

interface TrendScope {
  readonly childId: string;
  readonly period: Period;
  readonly session: GuardianSession;
  readonly path: string;
}

function currentPath(): string {
  return location.pathname + location.search;
}

class AnalysisPage {
  private readonly view = new AnalysisView({
    select: (childId) => this.select(childId),
    dates: (dates) => this.changeDates(dates),
    version: (version) => this.changeVersion(version),
    tabChanged: () => void this.loadTrends(),
    retry: () => void this.load(),
    stop: () => this.audio.stop(),
    toggle: (clip, control) => {
      if (this.childId && !this.request && !document.hidden) void this.audio.toggle(clip, control);
    },
  });
  private readonly audio = new AnalysisAudio(
    (message) => this.view.audioStatus(message),
    (status, clip) => {
      if (status === 401) this.suspend(expired, "account");
      else if (status === 409) this.suspend("监护权限已变化，请重新读取。", "retry");
      else void this.load(clip);
    },
  );
  private readonly channel =
    typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel("shenban.child-context");
  private request: AbortController | null = null;
  private trendRequest: AbortController | null = null;
  private trendScope: TrendScope | null = null;
  private expiry: ReturnType<typeof setTimeout> | undefined;
  private children: readonly ChildChoice[] = [];
  private childId: string | null = null;

  constructor() {
    window.addEventListener("popstate", () => this.restore());
    window.addEventListener("online", () => void this.load());
    window.addEventListener("offline", () => this.suspend(offline, "retry"));
    window.addEventListener("pagehide", () => this.suspend(checking));
    window.addEventListener("pageshow", (event) => {
      if (event.persisted) void this.load();
    });
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) this.suspend(checking);
      else void this.load();
    });
    this.channel?.addEventListener("message", (event: MessageEvent<unknown>) => {
      if (event.origin !== location.origin || !parseChildSelection(event.data)) return;
      this.suspend(checking);
      void this.load();
    });
    watchOfflineInvalidation((childId) => {
      const selected = this.childId ?? requestedChild(location.search);
      if (childId !== null && childId.toLowerCase() !== selected) return;
      if (childId === null || document.hidden) this.suspend(checking);
      void this.load();
    });
    this.restore();
  }

  private restore(): void {
    this.view.setDateInputs(new URLSearchParams(location.search));
    void this.load();
  }

  private select(childId: string): void {
    if (
      requestedChild(location.search) === childId ||
      !this.children.some((child) => child.childId === childId)
    ) {
      this.view.setChild(this.childId);
      return;
    }
    const params = new URLSearchParams(location.search);
    params.set("childId", childId);
    params.delete("analysisVersion");
    history.pushState(null, "", `${location.pathname}?${params}`);
    void this.load(undefined, true);
  }

  private changeDates(dates: AnalysisDates | null): void {
    if (!this.childId) return;
    const params = new URLSearchParams({ childId: this.childId });
    if (dates) {
      params.set("start", dates.start);
      params.set("end", dates.end);
    }
    const path = `${location.pathname}?${params}`;
    if (path !== currentPath()) history.pushState(null, "", path);
    this.view.dateIssue("");
    void this.load();
  }

  private changeVersion(version: string | null): void {
    if (!this.childId) return;
    const params = new URLSearchParams(location.search);
    if (version === null) params.delete("analysisVersion");
    else params.set("analysisVersion", version);
    const path = location.pathname + (params.size ? `?${params}` : "");
    if (path !== currentPath()) history.pushState(null, "", path);
    void this.load();
  }

  private clearTrends(): void {
    this.trendRequest?.abort();
    this.trendRequest = null;
    this.view.clearTrends();
  }

  private cancelReads(): void {
    this.request?.abort();
    this.request = null;
    this.trendScope = null;
    this.clearTrends();
  }

  private suspend(message: string, action?: NoticeAction): void {
    this.cancelReads();
    clearTimeout(this.expiry);
    this.audio.stop();
    this.childId = null;
    this.children = [];
    this.view.clear();
    this.view.setDirectory([], null);
    this.view.notice(message, action);
  }

  private bindExpiry(session: GuardianSession): void {
    const remaining = session.deadline - performance.now();
    if (remaining <= 0) throw new AnalysisError(401);
    clearTimeout(this.expiry);
    this.expiry = setTimeout(
      () => this.suspend(expired, "account"),
      Math.min(remaining, 2_147_483_647),
    );
  }

  private failure(error: unknown, session: GuardianSession | undefined): void {
    const status = error instanceof AnalysisError ? error.status : errorStatus(error);
    if (
      error instanceof AnalysisError &&
      error.code === "ANALYSIS_VERSION_UNAVAILABLE" &&
      this.childId
    ) {
      this.view.notice("当前周期已没有这个版本的适用评估。", "versions");
    } else if (status === 401) {
      this.suspend(expired, "account");
    } else if (error instanceof AnalysisError && session && this.childId && accessDenied(status)) {
      const childId = this.childId;
      forgetChild(session.sessionId, childId);
      this.children = this.children.filter((child) => child.childId !== childId);
      this.childId = null;
      this.view.setDirectory(this.children, null);
      this.view.notice("当前无法查看该孩子的音节分析。", "retry");
    } else if (accessDenied(status)) {
      this.suspend("当前账号没有可用的监护权限。", "account");
    } else if (status === 409) {
      this.suspend("监护权限已变化，请重新读取。", "retry");
    } else if (!navigator.onLine) {
      this.suspend(offline, "retry");
    } else if (status === 422 && session) {
      this.view.dateIssue("此日期范围无法查询，请核对开始和结束日期。");
      this.view.notice("请调整查询日期。", "retry");
    } else if (!session) {
      this.suspend("暂时无法核对账号和孩子资料，请重新读取。", "retry");
    } else {
      this.view.notice("暂时无法读取音节分析资料，请重新读取。", "retry");
    }
  }

  private async loadTrends(): Promise<void> {
    this.clearTrends();
    const scope = this.trendScope;
    if (!scope || !this.view.trendsVisible || document.hidden || scope.path !== currentPath())
      return;

    const request = new AbortController();
    this.trendRequest = request;
    const { signal } = request;
    const current = () => !signal.aborted && !document.hidden && scope.path === currentPath();
    this.view.trendStatus("正在读取能力趋势…");
    try {
      const data = await readAnalysisTrends(scope.session, scope.childId, scope.period, signal);
      if (current()) this.view.showTrends(data);
    } catch (error) {
      if (!current()) return;
      const status = error instanceof TrendsError ? error.status : errorStatus(error);
      if (status === 401) this.suspend(expired, "account");
      else if (status === 409 || accessDenied(status)) {
        this.suspend("监护权限已变化，请重新读取。", "retry");
      } else {
        this.view.clearTrends();
        this.view.trendStatus("暂时无法读取能力趋势。");
      }
    } finally {
      if (this.trendRequest === request) this.trendRequest = null;
    }
  }

  private async load(excluded?: ExampleClip, publish = false): Promise<void> {
    if (document.hidden) return;
    if (!navigator.onLine) {
      this.suspend(offline, "retry");
      return;
    }
    this.cancelReads();
    const request = new AbortController();
    this.request = request;
    const { signal } = request;
    const params = new URLSearchParams(location.search);
    const requested = requestedChild(location.search);
    const range = prefilledDates(params);
    const version = prefilledVersion(params);
    let path = currentPath();
    const current = () =>
      this.request === request && !signal.aborted && !document.hidden && path === currentPath();

    this.audio.stop();
    this.view.clear();
    this.childId = this.children.find((child) => child.childId === requested)?.childId ?? null;
    this.view.setChild(this.childId);
    this.view.setRecent(range === null);
    this.view.notice(checking);

    let session: GuardianSession | undefined;
    try {
      const initial = await readGuardian(signal);
      if (!current()) return;
      const directorySignal = AbortSignal.any([signal, AbortSignal.timeout(15_000)]);
      const choices = initial.childIds.length
        ? await childChoices(initial.childIds, directorySignal)
        : [];
      if (!current()) return;
      const verified = await confirmGuardian(initial, signal);
      if (!current()) return;
      session = verified;
      this.bindExpiry(verified);
      const child = selectVisibleChild(choices, requested, verified.sessionId);
      this.children = choices;
      this.childId = child?.childId ?? null;
      this.view.setDirectory(choices, this.childId);
      if (!child) {
        const message =
          requested === null ? "还没有可查看的孩子档案。" : "链接中的孩子无法核对，请重新选择。";
        this.view.notice(message, choices.length ? undefined : "retry");
        return;
      }

      if (requested === null) {
        params.set("childId", child.childId);
        history.replaceState(null, "", `${location.pathname}?${params}`);
        path = currentPath();
      }
      if (range === undefined) {
        this.view.dateIssue("链接须包含一组有效的开始和结束日期，请核对日期。");
        this.view.notice("请选择分析日期或查询近 7 天。");
        return;
      }
      if (version === undefined) {
        this.view.notice("分析版本链接无效，可重新读取当前周期。", "versions");
        return;
      }

      this.view.notice("正在读取音节分析…");
      const report = await readAnalysis(child.childId, range, signal, version);
      if (!current()) return;
      const renewed = await confirmGuardian(verified, signal);
      if (!current()) return;
      this.bindExpiry(renewed);
      rememberChild(renewed.sessionId, child.childId);
      if (publish) this.channel?.postMessage({ type: "child-selection", childId: child.childId });
      this.view.dateIssue("");
      const media = excluded?.kind === "synthetic" ? undefined : excluded;
      this.view.show(report, renewed, media, version);
      this.view.notice(excluded ? `所选${audioLabels[excluded.kind]}已无法访问。` : "");
      this.trendScope = { childId: child.childId, period: report.period, session: renewed, path };
      void this.loadTrends();
    } catch (error) {
      if (current()) this.failure(error, session);
    } finally {
      if (this.request === request) this.request = null;
    }
  }
}

new AnalysisPage();
