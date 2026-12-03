import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/duotone/style.css";
import { AccountError, restoreSession } from "../account/api.ts";
import { fromGuardianHome, guardianHomePath } from "../guardian-home/routes.ts";
import { ChildrenError, listChildren, readChild, readContext } from "./api.ts";
import { isUuid } from "./contracts.ts";
import type { Child, ChildAction } from "./contracts.ts";
import { loadPending } from "./data/pending.ts";
import { draftChanged } from "./data/profile.ts";
import { readInput } from "./flow/forms.ts";
import { stopPageMedia } from "./flow/media.ts";
import { ChildMutations } from "./flow/mutations.ts";
import { TrainingLimitDialog, type TrainingLimitScope } from "./flow/training-limit.ts";
import { busy, canEdit, initialState } from "./state.ts";
import type { Notice } from "./state.ts";
import { render } from "./view.ts";
import "./styles.css";

function locationChild(): string | null {
  const params = new URLSearchParams(location.search);
  const values = params.getAll("childId");
  return values.length === 1 && isUuid(values[0]) ? values[0] : null;
}

class ChildrenPage {
  readonly state = initialState(locationChild(), null);
  private readonly mutations = new ChildMutations(this);
  private readonly trainingLimit = new TrainingLimitDialog((error) => this.rejectAccess(error));
  private sessionController: AbortController | null = null;
  private listController: AbortController | null = null;
  private detailController: AbortController | null = null;
  private contextController: AbortController | null = null;
  private generation = 0;
  private listGeneration = 0;
  private detailGeneration = 0;
  private expiryTimer: ReturnType<typeof setTimeout> | null = null;
  private discardIntent: (() => void) | null = null;
  private returnFocus = "#ch-page-title";
  private previousActor: string | null = null;
  private channel: BroadcastChannel | null = null;

  constructor() {
    document.addEventListener("click", (event) => this.click(event));
    document.addEventListener("submit", (event) => this.submit(event));
    document.addEventListener("input", (event) => readInput(this.state, event.target));
    document.addEventListener("change", (event) => {
      if (readInput(this.state, event.target))
        this.render(`#ch-${this.state.editor?.draft.ageMode}`);
    });
    document.addEventListener(
      "cancel",
      (event) => {
        if (event.target instanceof HTMLDialogElement && event.target.id === "ch-dialog") {
          event.preventDefault();
          this.closeDialog();
        }
      },
      true,
    );
    document.addEventListener(
      "error",
      (event) => {
        const image = event.target;
        if (
          image instanceof HTMLImageElement &&
          image.hasAttribute("data-child-avatar") &&
          !image.src.endsWith("/assets/brand/companion.png")
        ) {
          image.src = "/assets/brand/companion.png";
          image.alt = "头像暂未载入，显示声伴默认头像";
        }
      },
      true,
    );
    window.addEventListener("online", () => this.connection(true));
    window.addEventListener("offline", () => this.connection(false));
    window.addEventListener("beforeunload", (event) => {
      if (this.state.pending || this.unsaved()) {
        event.preventDefault();
        event.returnValue = "";
      }
    });
    window.addEventListener("pagehide", () => this.suspend(true));
    window.addEventListener("pageshow", (event) => {
      if (event.persisted) void this.boot();
    });
    window.addEventListener("popstate", () => {
      const target = locationChild();
      this.location(this.state.selectedId);
      this.guard(() => {
        if (target) void this.selectChild(target);
        else this.clearSelection(true);
      });
    });
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) this.suspend(false);
      else void this.boot();
    });
    try {
      this.channel = new BroadcastChannel("shenban.child-context");
      this.channel.addEventListener("message", (event: MessageEvent<unknown>) =>
        this.externalSelection(event.data),
      );
    } catch {
      this.state.notice = {
        tone: "info",
        message: "当前浏览器无法接收其他页面的儿童变更提示。请在切换页面后重新核对儿童。",
      };
    }
    this.render();
    void this.boot();
  }

  render(focus?: string): void {
    this.trainingLimit.sync(this.trainingLimitScope());
    render(this.state, focus);
  }

  private trainingLimitScope(): TrainingLimitScope | null {
    const { access, child, detailPhase, modal, pending, selectedId, session } = this.state;
    if (
      access !== "ready" ||
      detailPhase !== "ready" ||
      !child ||
      child.childId !== selectedId ||
      !session ||
      modal ||
      pending
    )
      return null;
    return {
      childId: child.childId,
      nickname: child.nickname,
      sessionId: session.meta.sessionId,
      csrfToken: session.meta.csrfToken,
    };
  }

  private abortReads(): void {
    this.generation += 1;
    this.listGeneration += 1;
    this.detailGeneration += 1;
    this.sessionController?.abort();
    this.listController?.abort();
    this.detailController?.abort();
    this.contextController?.abort();
  }

  private suspend(leaving: boolean): void {
    this.abortReads();
    this.mutations.suspend();
    stopPageMedia();
    this.state.access = "stale";
    this.state.child = null;
    this.state.children = [];
    this.state.detailPhase = "idle";
    this.state.loadingMore = false;
    if (leaving) this.mutations.loseIdentity();
    this.render();
  }

  private async boot(): Promise<void> {
    this.abortReads();
    const generation = this.generation;
    const controller = new AbortController();
    this.sessionController = controller;
    this.state.access = "loading";
    this.state.child = null;
    this.state.children = [];
    this.state.detailPhase = "idle";
    this.state.listPhase = "loading";
    this.state.context = null;
    this.render();
    try {
      const session = await restoreSession(
        AbortSignal.any([controller.signal, AbortSignal.timeout(15000)]),
      );
      if (generation !== this.generation || controller.signal.aborted || document.hidden) return;
      if (this.previousActor !== session.data.userId) {
        this.mutations.loseIdentity();
        this.state.pending = loadPending(session.data.userId);
        this.state.pendingNotice = null;
        this.state.writePhase = this.state.pending ? "unknown" : "idle";
      }
      this.previousActor = session.data.userId;
      this.state.session = session;
      this.state.serverTime = session.meta.serverTime;
      if (session.data.status !== "active" || !session.data.roles.includes("guardian")) {
        this.rejectAccess(new ChildrenError("当前账号没有有效的监护管理身份。", 403));
        return;
      }
      this.state.access = "ready";
      if (this.expiryTimer) clearTimeout(this.expiryTimer);
      const lifetime =
        Date.parse(session.meta.sessionExpiresAt) - Date.parse(session.meta.serverTime);
      this.expiryTimer = setTimeout(
        () => this.rejectAccess(new ChildrenError("会话已到期，请重新登录。", 401)),
        Math.min(Math.max(0, lifetime), 2147483647),
      );
      this.render();
      const results = await Promise.allSettled([this.loadList(), this.loadContext()]);
      if (generation !== this.generation || this.state.access !== "ready" || document.hidden)
        return;
      for (const result of results) {
        if (result.status === "rejected") this.state.notice = this.failure(result.reason);
      }
      if (this.state.selectedId && !this.state.child)
        await this.selectChild(this.state.selectedId, false);
      if (generation !== this.generation || this.state.access !== "ready") return;
      if (this.state.pending && !busy(this.state)) await this.mutations.query();
    } catch (error: unknown) {
      if (generation !== this.generation || controller.signal.aborted) return;
      if (!this.rejectAccess(error)) {
        this.state.access = "error";
        this.state.notice = this.failure(error);
        this.render("#ch-access-title");
      }
    }
  }

  private async loadContext(): Promise<void> {
    this.contextController?.abort();
    const controller = new AbortController();
    this.contextController = controller;
    const generation = this.generation;
    this.state.contextError = null;
    try {
      const reply = await readContext(controller.signal);
      if (
        controller.signal.aborted ||
        generation !== this.generation ||
        this.state.access !== "ready"
      )
        return;
      this.state.context = reply.data;
      this.state.serverTime = reply.meta.serverTime;
    } catch (error: unknown) {
      if (controller.signal.aborted || generation !== this.generation || this.rejectAccess(error))
        return;
      this.state.context = null;
      this.state.contextError = this.failure(error).message;
    }
    this.render();
  }

  private async loadList(append = false): Promise<void> {
    this.listController?.abort();
    const controller = new AbortController();
    this.listController = controller;
    const generation = ++this.listGeneration;
    const cursor = append ? this.state.nextCursor : null;
    if (append && !cursor) return;
    if (append) this.state.loadingMore = true;
    else {
      this.state.listPhase = "loading";
      this.state.children = [];
      this.state.nextCursor = null;
      this.state.hasMore = false;
    }
    this.state.listNotice = null;
    this.render();
    try {
      const reply = await listChildren(this.state.query, cursor, controller.signal);
      if (
        generation !== this.listGeneration ||
        controller.signal.aborted ||
        this.state.access !== "ready"
      )
        return;
      if (append && reply.meta.hasMore && reply.meta.nextCursor === cursor) {
        throw new ChildrenError("服务返回了重复分页位置，已保留已加载内容，请重新读取列表。");
      }
      const children = append ? [...this.state.children] : [];
      for (const child of reply.data) {
        if (child.status !== "active") continue;
        const index = children.findIndex((item) => item.childId === child.childId);
        if (index < 0) children.push(child);
        else children[index] = child;
      }
      this.state.children = children;
      this.state.nextCursor = reply.meta.nextCursor;
      this.state.hasMore = reply.meta.hasMore;
      this.state.serverTime = reply.meta.serverTime;
      this.state.listPhase = "ready";
      if (!children.length && !this.state.hasMore) this.clearSelection(false, false);
    } catch (error: unknown) {
      if (
        generation !== this.listGeneration ||
        controller.signal.aborted ||
        this.rejectAccess(error)
      )
        return;
      this.state.listNotice = this.failure(error);
      this.state.listPhase = "error";
    } finally {
      if (generation === this.listGeneration) {
        this.state.loadingMore = false;
        this.render();
      }
    }
  }

  async selectChild(childId: string, publish = true): Promise<void> {
    if (!isUuid(childId) || this.state.access !== "ready" || !this.state.online) return;
    this.detailController?.abort();
    const controller = new AbortController();
    this.detailController = controller;
    const generation = ++this.detailGeneration;
    stopPageMedia();
    this.state.child = null;
    this.state.detailNotice = null;
    this.state.selectedId = childId;
    this.state.detailPhase = "loading";
    this.location(childId);
    if (publish) this.broadcast(null);
    this.render();
    try {
      const reply = await readChild(childId, controller.signal);
      if (
        generation !== this.detailGeneration ||
        controller.signal.aborted ||
        this.state.selectedId !== childId ||
        this.state.access !== "ready"
      )
        return;
      if (reply.data.childId !== childId || reply.data.status !== "active") {
        throw new ChildrenError("儿童档案与当前选择不一致，请重新读取。", 404);
      }
      this.state.child = reply.data;
      this.state.detailPhase = "ready";
      this.state.serverTime = reply.meta.serverTime;
      if (publish) this.broadcast(childId);
      this.render(publish ? "#ch-detail-title" : undefined);
    } catch (error: unknown) {
      if (generation !== this.detailGeneration || controller.signal.aborted) return;
      const forbidden = error instanceof ChildrenError && error.status === 403;
      if (!forbidden && this.rejectAccess(error)) return;
      this.state.child = null;
      this.state.detailPhase = "error";
      this.state.detailNotice = forbidden
        ? {
            tone: "error",
            message: "当前身份已无权读取这位孩子。旧详情已清空，请选择其他有权访问的儿童。",
          }
        : error instanceof ChildrenError && error.status === 404
          ? {
              tone: "error",
              message: "儿童档案不存在或本人关联已不再有效。请选择其他孩子，或重新读取列表。",
            }
          : this.failure(error);
      if (forbidden || (error instanceof ChildrenError && error.status === 404)) {
        this.state.children = this.state.children.filter((child) => child.childId !== childId);
        this.broadcast(null);
      }
      this.render();
    }
  }

  private clearSelection(publish: boolean, update = true): void {
    this.detailController?.abort();
    this.detailGeneration += 1;
    stopPageMedia();
    this.state.selectedId = null;
    this.state.child = null;
    this.state.detailPhase = "idle";
    this.state.detailNotice = null;
    this.location(null);
    if (publish) this.broadcast(null);
    if (update) this.render();
  }

  private location(childId: string | null): void {
    const params = new URLSearchParams();
    if (childId) params.set("childId", childId);
    if (fromGuardianHome(location.search)) params.set("source", "HME");
    history.replaceState(null, "", `${location.pathname}${params.size ? `?${params}` : ""}`);
  }

  private broadcast(childId: string | null): void {
    try {
      this.channel?.postMessage({ type: "child-selection", childId });
    } catch {
      return;
    }
  }

  private externalSelection(value: unknown): void {
    if (
      typeof value !== "object" ||
      value === null ||
      !("type" in value) ||
      value.type !== "child-selection" ||
      !("childId" in value) ||
      (value.childId !== null && !isUuid(value.childId))
    )
      return;
    this.detailController?.abort();
    this.detailGeneration += 1;
    stopPageMedia();
    this.state.child = null;
    this.state.detailPhase = this.state.selectedId ? "error" : "idle";
    this.state.detailNotice = {
      tone: "info",
      message: "其他页面更新了儿童选择。请重新核对当前儿童，消息本身不授予访问权限。",
    };
    this.state.notice = this.state.detailNotice;
    this.render("#ch-page-notice");
  }

  rejectAccess(error: unknown): boolean {
    const status =
      error instanceof ChildrenError || error instanceof AccountError ? error.status : 0;
    if (status !== 401 && status !== 403) return false;
    this.abortReads();
    this.mutations.loseIdentity();
    stopPageMedia();
    this.state.access = status === 401 ? "signedOut" : "forbidden";
    this.state.session = null;
    this.state.child = null;
    this.state.children = [];
    this.state.context = null;
    this.state.notice = this.failure(error);
    this.render("#ch-access-title");
    return true;
  }

  private unsaved(): boolean {
    return (
      (!!this.state.editor && draftChanged(this.state.editor)) ||
      !!this.state.archive?.reason.trim()
    );
  }

  private guard(intent: () => void): void {
    if (this.state.access !== "ready") {
      intent();
      return;
    }
    if (busy(this.state) || this.state.pending) {
      this.state.pendingNotice = {
        tone: "info",
        message: "请先确认原操作结果。收起窗口不会取消已提交请求，也不会改变原请求键。",
      };
      this.state.modal = null;
      this.render("#ch-pending-title");
      return;
    }
    if (this.unsaved()) {
      this.discardIntent = intent;
      this.state.modal = "discard";
      this.render('[data-action="keep-editing"]');
      return;
    }
    this.mutations.disposeDrafts();
    intent();
  }

  private closeDialog(): void {
    if (busy(this.state)) return;
    if (this.state.modal === "discard") {
      this.keepEditing();
      return;
    }
    if (this.state.pending) {
      this.state.modal = null;
      this.render("#ch-pending-title");
      return;
    }
    this.guard(() => this.render(this.returnFocus));
  }

  private keepEditing(): void {
    this.discardIntent = null;
    this.state.modal = this.state.editor ? "edit" : this.state.archive ? "archive" : null;
    this.render(this.state.editor ? "#ch-nickname" : "#ch-archive-reason");
  }

  private connection(online: boolean): void {
    this.state.online = online;
    if (!online) stopPageMedia();
    else
      this.state.notice = {
        tone: "info",
        message: this.state.pending
          ? "网络已恢复，请查询原操作结果后再继续。"
          : "网络已恢复，请重新读取当前儿童与档案规则后再编辑。",
      };
    this.render();
  }

  private search(clear = false): void {
    this.guard(() => {
      this.state.search = clear ? "" : this.state.search;
      this.state.query = this.state.search.trim();
      this.clearSelection(true, false);
      void this.loadList();
    });
  }

  private async openChildAction(childId: string, action: "edit" | "archive"): Promise<void> {
    if (!canEdit(this.state)) return;
    const generation = this.detailGeneration + 1;
    await this.selectChild(childId);
    if (generation !== this.detailGeneration) return;
    const child = this.state.child;
    if (!child || child.childId !== childId || this.state.detailPhase !== "ready") return;
    if (action === "edit") this.mutations.openEditor(child);
    else this.mutations.openArchive(child);
  }

  async afterMutation(child: Child, action: ChildAction): Promise<void> {
    if (action === "archive") {
      const archivedCurrent = this.state.selectedId === child.childId;
      if (archivedCurrent) this.clearSelection(true, false);
      this.state.search = "";
      this.state.query = "";
      await this.loadList();
      if (this.state.access !== "ready") return;
      if (archivedCurrent && this.state.children[0])
        await this.selectChild(this.state.children[0].childId);
    } else {
      this.state.child = null;
      this.state.detailPhase = "loading";
      await this.loadList();
      if (this.state.access === "ready") await this.selectChild(child.childId);
    }
  }

  private submit(event: SubmitEvent): void {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    if (!["ch-search-form", "ch-edit-form", "ch-archive-form"].includes(form.id)) return;
    event.preventDefault();
    if (form.id === "ch-search-form") this.search();
    if (form.id === "ch-edit-form") void this.mutations.save();
    if (form.id === "ch-archive-form") void this.mutations.archive();
  }

  private click(event: MouseEvent): void {
    if (!(event.target instanceof Element)) return;
    const link = event.target.closest<HTMLAnchorElement>("#children-app a[data-leave]");
    if (link) {
      event.preventDefault();
      if (link.getAttribute("aria-disabled") === "true") return;
      this.guard(() => location.assign(link.href));
      return;
    }
    const target = event.target.closest<HTMLButtonElement>("#children-app button[data-action]");
    if (!target || target.disabled) return;
    const action = target.dataset.action;
    const childId = target.dataset.childId;
    if (action === "select" && isUuid(childId))
      this.guard(() => {
        void this.selectChild(childId);
      });
    if ((action === "edit" || action === "archive") && isUuid(childId)) {
      this.returnFocus = `[data-action="${action}"][data-child-id="${childId}"]`;
      this.guard(() => {
        void this.openChildAction(childId, action);
      });
    }
    if (action === "training-limit" && this.state.online) {
      const scope = this.trainingLimitScope();
      if (scope && scope.childId === childId) this.trainingLimit.open(scope);
    }
    if (action === "close-dialog") this.closeDialog();
    if (action === "keep-editing") this.keepEditing();
    if (action === "discard-draft") {
      const intent = this.discardIntent;
      this.discardIntent = null;
      this.mutations.disposeDrafts();
      if (intent) intent();
      else this.render(this.returnFocus);
    }
    if (action === "pick-avatar") void this.mutations.pickAvatar();
    if (action === "default-avatar") this.mutations.defaultAvatar();
    if (action === "read-latest") void this.mutations.readLatest();
    if (action === "rebase-editor") this.mutations.adoptLatest();
    if (action === "read-archive-latest") void this.mutations.readArchiveLatest();
    if (action === "rebase-archive") this.mutations.adoptArchiveLatest();
    if (action === "view-pending-draft" && !busy(this.state) && this.state.pending) {
      this.state.modal = this.state.editor ? "edit" : this.state.archive ? "archive" : null;
      this.render("#ch-dialog-title");
    }
    if (action === "query-operation") void this.mutations.query();
    if (action === "retry-operation") void this.mutations.retry();
    if (action === "reload") void this.boot();
    if (action === "refresh")
      this.guard(() => {
        void this.boot();
      });
    if (action === "reload-context") void this.loadContext();
    if (action === "retry-list") void this.loadList();
    if (action === "load-more" && !this.state.loadingMore) void this.loadList(true);
    if (action === "clear-search") this.search(true);
    if (action === "retry-detail" && this.state.selectedId)
      void this.selectChild(this.state.selectedId);
    if (action === "back")
      this.guard(() => {
        if (fromGuardianHome(location.search)) {
          const { access, online, child, selectedId } = this.state;
          const childId =
            access === "ready" && online && child?.childId === selectedId ? selectedId : null;
          location.assign(guardianHomePath(childId));
        } else if (history.length > 1) history.back();
        else location.assign("/account?next=/children");
      });
  }

  private failure(error: unknown): Notice {
    return {
      tone: "error",
      message: error instanceof Error ? error.message : "请求未完成，请重试。",
      requestId:
        error instanceof ChildrenError
          ? error.details?.requestId
          : error instanceof AccountError
            ? error.requestId
            : null,
    };
  }
}

new ChildrenPage();
