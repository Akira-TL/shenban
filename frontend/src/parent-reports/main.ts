import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/bold/style.css";
import "@phosphor-icons/web/duotone/style.css";
import "./style.css";
import "../professional-reports/export/style.css";

import { AccountError } from "../account/api.ts";
import { watchOfflineInvalidation } from "../child-context/offline-access.ts";
import { parseChildSelection } from "../child-context/selection.ts";
import { sameId } from "../grants/api/primitives.ts";
import {
  confirmGuardian,
  errorStatus,
  readGuardian,
  sameScope,
  type GuardianSession,
} from "../parent-overview/access.ts";
import { samePeriod } from "../parent-overview/contracts.ts";
import {
  forgetChild,
  rememberChild,
  requestedChild,
  selectVisibleChild,
} from "../parent-overview/selection.ts";
import { PlanError } from "../plans/api.ts";
import { childChoices, type ChildChoice } from "../recognition-profile/access.ts";
import {
  listObservations,
  observationCsrf,
  ObservationError,
  readObservation,
  writeObservation,
} from "./api.ts";
import {
  checkObservation,
  inPeriod,
  prepareObservation,
  reportsPath,
  selectedWeek,
  type FamilyObservation,
  type ObservationInput,
  type ObservationPage,
  type ObservationWrite,
  type Week,
} from "./contracts.ts";
import { EditorView, type EditorState } from "./editor.ts";
import { requestedReportVersion } from "./navigation.ts";
import { SignedReports, type ReportTarget } from "./professional.ts";
import { control, ReportsView } from "./view.ts";

interface Workspace {
  readonly child: ChildChoice;
  session: GuardianSession;
  page: ObservationPage;
}

interface Load {
  readonly controller: AbortController;
  readonly week: Week;
  readonly reportVersionId: string | null | undefined;
  readonly cursors: Set<string>;
  path: string;
  childId: string | null;
  session: GuardianSession | null;
  workspace: Workspace | null;
  paging: boolean;
}

interface Draft extends EditorState {
  readonly childId: string;
  readonly week: Week;
  readonly session: GuardianSession;
  pending: ObservationWrite | null;
}

interface Saved {
  readonly data: FamilyObservation;
  readonly session: GuardianSession;
  readonly edited: boolean;
}

interface ReloadOptions {
  readonly focus?: "child" | Week;
  readonly publish?: boolean;
  readonly saved?: Saved;
}

const checking = "正在核对账号和孩子资料…";
const offline = "当前离线，联网后可重新读取。";
const pendingNotice = "保存结果尚未确认，可以用原提交重试。";

function currentPath(): string {
  return location.pathname + location.search;
}

class ReportsPage {
  private readonly view = new ReportsView({
    selectChild: (id) => this.selectChild(id),
    selectWeek: (week) => this.selectWeek(week),
    refresh: () => void this.load(),
    more: () => void this.more(),
    add: () => this.openEditor(),
    edit: (id) => this.openEditor(id),
  });
  private readonly professional = new SignedReports();
  private readonly editor = new EditorView({
    changed: (input) => this.updateDraft(input),
    cancel: () => this.cancel(),
    save: () => void this.save(),
    review: () => void this.review(),
    confirm: () => this.acceptRevision(),
    refresh: () => void this.load(),
  });
  private readonly channel =
    typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel("shenban.child-context");
  private loadState: Load | null = null;
  private directory: readonly ChildChoice[] = [];
  private draft: Draft | null = null;
  private expiry: ReturnType<typeof setTimeout> | undefined;

  constructor() {
    window.addEventListener("popstate", () => {
      this.reset(false);
      void this.load();
    });
    window.addEventListener("pagehide", (event) => {
      this.reset(false);
      if (!event.persisted) this.channel?.close();
    });
    window.addEventListener("pageshow", (event) => {
      if (event.persisted && !this.loadState) void this.load();
    });
    window.addEventListener("online", () => void this.load());
    window.addEventListener("offline", () => {
      this.reset(true);
      this.view.notice(offline, "retry");
    });
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) {
        this.reset(true);
        this.view.notice(checking);
      } else {
        void this.load();
      }
    });
    this.channel?.addEventListener("message", (event: MessageEvent<unknown>) => {
      if (event.origin === location.origin && parseChildSelection(event.data)) void this.load();
    });
    watchOfflineInvalidation((childId) => {
      const selected =
        this.loadState?.childId ?? requestedChild(location.search) ?? this.draft?.childId;
      if (childId !== null && selected && !sameId(childId, selected)) return;
      this.draft = null;
      if (document.hidden) this.reset(false);
      else void this.load();
    });
    void this.load();
  }

  private current(load: Load): boolean {
    return (
      this.loadState === load &&
      !document.hidden &&
      !load.controller.signal.aborted &&
      currentPath() === load.path
    );
  }

  private ready(): { load: Load; workspace: Workspace } | null {
    const load = this.loadState;
    const workspace = load?.workspace;
    if (
      !load ||
      !workspace ||
      !this.current(load) ||
      workspace.session.deadline <= performance.now()
    ) {
      return null;
    }
    return { load, workspace };
  }

  private reset(keepDraft: boolean): void {
    this.loadState?.controller.abort();
    this.loadState = null;
    this.directory = [];
    clearTimeout(this.expiry);
    if (!keepDraft) this.draft = null;
    if (this.draft) {
      if (this.draft.busy === "save") {
        this.draft.uncertain = true;
        this.draft.notice = pendingNotice;
      }
      this.draft.busy = null;
      if (this.draft.conflict) this.draft.conflict.current = null;
    }
    this.view.clear();
    this.professional.clear();
    this.view.setLinks(false, null);
    this.view.setDirectory([], null, selectedWeek(location.search));
    this.editor.close();
  }

  private selectChild(childId: string): void {
    const load = this.loadState;
    if (
      document.hidden ||
      (load && (!this.current(load) || childId === load.childId)) ||
      (load && load.reportVersionId !== null) ||
      !this.directory.some((child) => child.childId === childId)
    )
      return;
    this.draft = null;
    history.pushState(null, "", reportsPath(childId, load?.week ?? selectedWeek(location.search)));
    void this.load({ focus: "child", publish: true });
  }

  private selectWeek(week: Week): void {
    const load = this.loadState;
    if (
      !load?.childId ||
      !this.current(load) ||
      load.reportVersionId !== null ||
      load.week === week
    ) {
      return;
    }
    this.draft = null;
    history.pushState(null, "", reportsPath(load.childId, week));
    void this.load({ focus: week });
  }

  private bind(load: Load, session: GuardianSession): void {
    const remaining = session.deadline - performance.now();
    if (remaining <= 0) throw new AccountError("当前会话已失效，请重新登录。", 401);
    load.session = session;
    if (load.workspace) load.workspace.session = session;
    clearTimeout(this.expiry);
    this.expiry = setTimeout(
      () => {
        if (this.loadState !== load) return;
        this.reset(false);
        this.view.notice("会话已到期，请重新登录。", "account");
      },
      Math.min(remaining, 2_147_483_647),
    );
  }

  private checkDraft(load: Load, session: GuardianSession, childId: string | null): void {
    const draft = this.draft;
    if (
      draft &&
      (draft.childId !== childId || draft.week !== load.week || !sameScope(draft.session, session))
    ) {
      this.draft = null;
    }
  }

  private async load(options: ReloadOptions = {}): Promise<void> {
    if (document.hidden) return;
    this.reset(true);
    if (!navigator.onLine) {
      this.view.notice(offline, "retry");
      return;
    }
    const load: Load = {
      controller: new AbortController(),
      week: selectedWeek(location.search),
      reportVersionId: requestedReportVersion(location.search),
      path: currentPath(),
      cursors: new Set(),
      childId: null,
      session: null,
      workspace: null,
      paging: false,
    };
    this.loadState = load;
    const requested = requestedChild(location.search);
    const { signal } = load.controller;
    this.view.notice(checking);
    try {
      const initial = await readGuardian(signal);
      if (!this.current(load)) return;
      if (this.draft && !sameScope(this.draft.session, initial)) this.draft = null;
      const choices = initial.childIds.length ? await childChoices(initial.childIds, signal) : [];
      const session = await confirmGuardian(initial, signal);
      if (!this.current(load)) return;
      this.directory = choices;
      const child = selectVisibleChild(choices, requested, session.sessionId);
      load.childId = child?.childId ?? null;
      const exact = load.reportVersionId !== null;
      if (exact) this.draft = null;
      else this.checkDraft(load, session, load.childId);
      this.bind(load, session);
      this.view.setDirectory(choices, load.childId, load.week, exact);
      this.view.setLinks(true, null);
      if (options.focus) this.view.focusFilter(options.focus);
      if (load.reportVersionId === undefined) {
        this.view.notice("链接中的报告版本标识无效。");
        return;
      }
      if (!child) {
        const message =
          requested === null
            ? "当前账号还没有可查看的孩子档案。"
            : "链接中的孩子当前不可访问，请重新选择。";
        this.view.notice(message, choices.length ? undefined : "retry");
        return;
      }
      if (load.reportVersionId !== null) {
        this.view.setLinks(true, child.childId);
        this.view.notice("");
        this.showReports(load, child, { reportVersionId: load.reportVersionId });
        return;
      }
      if (requested === null) {
        history.replaceState(history.state, "", reportsPath(child.childId, load.week));
        load.path = currentPath();
      }
      this.view.notice("正在读取家庭观察…");
      const page = await listObservations(child.childId, load.week, null, signal);
      const verified = await confirmGuardian(session, signal);
      if (!this.current(load)) return;
      this.showWorkspace(load, { child, session: verified, page }, options);
      this.showReports(load, child, { period: page.period, week: load.week });
    } catch (error) {
      if (!this.current(load) || this.denied(error, load)) return;
      const unavailable =
        load.reportVersionId === null
          ? "暂时无法读取家庭观察，请重新读取。"
          : "暂时无法核对账号和孩子资料，请重新读取。";
      const message = this.savedHere(load, options.saved)
        ? "家庭观察已保存。列表暂时无法刷新，请重新读取。"
        : this.draft && load.session
          ? "暂时无法读取家庭观察。草稿已保留，刷新后可继续。"
          : unavailable;
      this.view.notice(message, "retry");
    }
  }

  private showReports(load: Load, child: ChildChoice, target: ReportTarget): void {
    const { session } = load;
    if (!session) return;
    this.professional.show(target, {
      child,
      requesterId: session.userId,
      signal: load.controller.signal,
      current: () => this.current(load),
      csrf: async (signal) => {
        try {
          return await observationCsrf(session, signal);
        } catch (error) {
          if (!signal.aborted && this.current(load) && this.denied(error, load))
            control("title", HTMLHeadingElement).focus();
          throw error;
        }
      },
      verify: async () => {
        if (!load.session || !this.current(load)) return false;
        const session = await confirmGuardian(load.session, load.controller.signal);
        if (!this.current(load)) return false;
        this.bind(load, session);
        return true;
      },
      reject: (error) =>
        (error instanceof AccountError || (error instanceof PlanError && error.status === 401)) &&
        this.denied(error, load),
    });
  }

  private showWorkspace(load: Load, workspace: Workspace, options: ReloadOptions): void {
    const { child, session, page } = workspace;
    load.workspace = workspace;
    this.bind(load, session);
    rememberChild(session.sessionId, child.childId);
    if (options.publish)
      this.channel?.postMessage({ type: "child-selection", childId: child.childId });
    this.view.setLinks(true, child.childId);
    this.view.paging(false, "");
    this.view.showPage(page, load.week, session.userId);
    const saved = options.saved;
    if (this.savedHere(load, saved)) {
      const message = saved.edited ? "家庭观察已修订。" : "家庭观察已新增。";
      const period = inPeriod(saved.data.date, page.period)
        ? ""
        : `记录日期为 ${saved.data.date}，已归入该日期所在的周期。`;
      this.view.notice(message + period);
      if (document.activeElement === document.body)
        this.view.editorOpener(saved.data.observationId).focus();
    } else {
      this.view.notice("");
    }
    if (this.draft) {
      this.editor.open(this.draft, child.nickname, page.today);
      if (this.draft.conflict) void this.review();
    }
  }

  private savedHere(load: Load, saved?: Saved): saved is Saved {
    return (
      !!saved &&
      !!load.session &&
      !!load.childId &&
      sameId(saved.data.childId, load.childId) &&
      sameScope(saved.session, load.session)
    );
  }

  private denied(error: unknown, load: Load): boolean {
    const status =
      error instanceof ObservationError || error instanceof PlanError
        ? error.status
        : errorStatus(error);
    if (status === 401 || (status === 403 && error instanceof AccountError)) {
      this.reset(false);
      this.view.notice("请使用有权访问的监护人账号。", "account");
    } else if (status === 409 && error instanceof AccountError) {
      this.reset(false);
      this.view.notice("监护权限已变化，请重新读取。", "retry");
    } else if ([403, 404, 410].includes(status)) {
      const { childId, session, week } = load;
      const exact = load.reportVersionId !== null;
      const choices = this.directory.filter((child) => child.childId !== childId);
      if (!exact && childId && session) forgetChild(session.sessionId, childId);
      this.reset(false);
      this.directory = choices;
      this.view.setDirectory(choices, null, week, exact);
      this.view.setLinks(!!session, null);
      this.view.notice(
        exact ? "当前无法访问所选孩子的签发报告。" : "当前无法访问所选孩子的家庭观察。",
        "retry",
      );
      control("title", HTMLHeadingElement).focus();
    } else {
      return false;
    }
    return true;
  }

  private async more(): Promise<void> {
    const active = this.ready();
    if (!active || active.load.paging) return;
    const { load, workspace } = active;
    const {
      controller: { signal },
      week,
    } = load;
    const cursor = workspace.page.nextCursor;
    if (!cursor) return;
    load.paging = true;
    this.view.paging(true, "正在加载更多观察…");
    try {
      const page = await listObservations(workspace.child.childId, week, cursor, signal);
      const session = await confirmGuardian(workspace.session, signal);
      if (!this.current(load)) return;
      if (!samePeriod(workspace.page.period, page.period)) {
        void this.load();
        return;
      }
      if (page.nextCursor && load.cursors.has(page.nextCursor)) throw new ObservationError();
      load.cursors.add(cursor);
      const records = new Map(
        workspace.page.records.map((record) => [record.observationId.toLowerCase(), record]),
      );
      for (const record of page.records) {
        const id = record.observationId.toLowerCase();
        if (record.revision >= (records.get(id)?.revision ?? 0)) records.set(id, record);
      }
      workspace.page = { ...page, records: Array.from(records.values()) };
      this.bind(load, session);
      this.view.showPage(workspace.page, week, session.userId);
      this.view.paging(false, page.nextCursor ? "" : "已显示该周期的全部家庭观察。");
    } catch (error) {
      if (this.current(load) && !this.denied(error, load)) {
        this.view.paging(false, "暂时无法加载更多观察，请重试或刷新列表。");
      }
    } finally {
      load.paging = false;
    }
  }

  private openEditor(id?: string): void {
    const active = this.ready();
    if (!active || this.draft) return;
    const { load, workspace } = active;
    const { child, session, page } = workspace;
    const record = id
      ? page.records.find(
          (current) =>
            sameId(current.observationId, id) && sameId(current.authorId, session.userId),
        )
      : null;
    if (id && !record) return;
    this.draft = {
      childId: child.childId,
      session,
      week: load.week,
      target: record
        ? { observationId: record.observationId, expectedRevision: record.revision }
        : null,
      input: record
        ? { date: record.date, text: record.text }
        : { date: page.today < page.period.end ? page.today : page.period.end, text: "" },
      pending: null,
      conflict: null,
      issues: {},
      notice: "",
      busy: null,
      uncertain: false,
    };
    this.editor.open(this.draft, child.nickname, page.today);
  }

  private updateDraft(input: ObservationInput): void {
    const draft = this.draft;
    if (!this.ready() || !draft || draft.uncertain || draft.busy === "save") return;
    draft.issues = {
      date: input.date === draft.input.date ? draft.issues.date : undefined,
      text: input.text === draft.input.text ? draft.issues.text : undefined,
    };
    draft.input = input;
    this.editor.update(draft);
  }

  private cancel(): void {
    const draft = this.draft;
    if (!draft || draft.busy === "save") return;
    this.draft = null;
    this.editor.close();
    this.view.editorOpener(draft.target?.observationId).focus();
  }

  private async save(): Promise<void> {
    const active = this.ready();
    const draft = this.draft;
    if (!active || !draft || draft.busy || draft.conflict) return;
    const { load, workspace } = active;
    draft.issues = checkObservation(draft.input, workspace.page.today);
    if (draft.issues.date || draft.issues.text) {
      this.editor.update(draft);
      this.editor.focusIssue(draft.issues);
      return;
    }
    const operation = prepareObservation(draft.input, draft.target, draft.pending);
    const signal = load.controller.signal;
    draft.pending = operation;
    draft.busy = "save";
    draft.notice = "正在保存家庭观察…";
    this.editor.update(draft);
    let sent = draft.uncertain;
    try {
      if (draft.uncertain && operation.target) {
        await readObservation(draft.childId, operation.target.observationId, signal);
      }
      const csrf = await observationCsrf(workspace.session, signal);
      if (!this.current(load) || this.draft !== draft) return;
      sent = true;
      const data = await writeObservation(draft.childId, operation, csrf, signal);
      const session = await confirmGuardian(workspace.session, signal);
      if (!this.current(load) || this.draft !== draft) return;
      if (!sameId(data.authorId, session.userId)) throw new ObservationError();
      this.draft = null;
      void this.load({ saved: { data, session, edited: !!operation.target } });
    } catch (error) {
      if (!this.current(load) || this.draft !== draft || this.denied(error, load)) return;
      this.saveFailed(draft, error, sent);
    }
  }

  private saveFailed(draft: Draft, error: unknown, sent: boolean): void {
    draft.busy = null;
    if (
      error instanceof ObservationError &&
      error.status === 409 &&
      error.code === "REVISION_CONFLICT" &&
      draft.target
    ) {
      draft.uncertain = false;
      draft.pending = null;
      draft.conflict = { reportedRevision: error.currentRevision, current: null };
      void this.review();
      return;
    }
    if (error instanceof ObservationError && error.status === 422) {
      draft.uncertain = false;
      draft.notice = "服务端未通过校验，请核对输入后再保存。";
      draft.issues = {
        date: error.fields.includes("date") ? "请核对家庭日期后重试。" : undefined,
        text: error.fields.includes("text") ? "请核对观察内容后重试。" : undefined,
      };
    } else {
      draft.uncertain = sent;
      draft.notice =
        error instanceof ObservationError && error.status === 429
          ? "操作较频繁，请稍后重试本次保存。"
          : sent
            ? pendingNotice
            : "暂时无法核对当前账号，草稿已保留，可以重试保存。";
    }
    this.editor.update(draft);
    this.editor.focusIssue(draft.issues);
  }

  private async review(): Promise<void> {
    const active = this.ready();
    const draft = this.draft;
    const conflict = draft?.conflict;
    const target = draft?.target;
    if (!active || !draft || !conflict || !target || draft.busy) return;
    const { load, workspace } = active;
    const { signal } = load.controller;
    draft.busy = "review";
    draft.notice = "正在读取服务端版本…";
    this.editor.update(draft);
    try {
      const latest = await readObservation(draft.childId, target.observationId, signal);
      const session = await confirmGuardian(workspace.session, signal);
      if (!this.current(load) || this.draft !== draft) return;
      if (!sameId(latest.authorId, session.userId)) throw new ObservationError(403);
      if (latest.revision < (conflict.reportedRevision ?? 1)) {
        throw new ObservationError();
      }
      this.bind(load, session);
      conflict.current = latest;
      draft.notice = "";
    } catch (error) {
      if (!this.current(load) || this.draft !== draft || this.denied(error, load)) return;
      draft.notice = "暂时无法核对服务端版本。草稿已保留，请重新读取当前版本。";
    }
    draft.busy = null;
    this.editor.update(draft);
    this.editor.focusReview();
  }

  private acceptRevision(): void {
    const draft = this.draft;
    const latest = draft?.conflict?.current;
    if (!this.ready() || !draft || !latest || draft.busy) return;
    draft.target = { observationId: latest.observationId, expectedRevision: latest.revision };
    draft.conflict = null;
    draft.notice = `已核对第 ${latest.revision} 版。可以继续修改草稿并保存修订。`;
    this.editor.update(draft);
    this.editor.focusText();
  }
}

new ReportsPage();
