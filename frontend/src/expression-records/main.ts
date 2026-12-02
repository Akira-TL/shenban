import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/bold/style.css";
import "./styles/page.css";
import "./styles/detail.css";
import "./styles/export.css";
import { AccountError, restoreSession } from "../account/api.ts";
import type { IdentityResponse } from "../account/contracts.ts";
import { ChildrenError, listChildren, readChild } from "../children/api.ts";
import type { Child } from "../children/contracts.ts";
import { GrantError } from "../grants/api/errors.ts";
import { readGrantManagementContext } from "../grants/api/management.ts";
import { sameId } from "../grants/api/primitives.ts";
import { fromGuardianHome, guardianHomePath } from "../guardian-home/routes.ts";
import { isUuid } from "../member-invitations/primitives.ts";
import { isAccessError, RecordsError } from "./api.ts";
import { RecordDetail } from "./detail.ts";
import { RecordExport } from "./export.ts";
import { RecordList } from "./list.ts";
import { datesIn, element, notice } from "./view.ts";

function locationChild(): string | null {
  const values = new URLSearchParams(location.search).getAll("childId");
  if (!values.length) return null;
  const id = values[0];
  if (values.length !== 1 || !isUuid(id)) throw new RecordsError("链接中的儿童标识无效。", 404);
  return id.toLowerCase();
}

async function sessionFor(signal: AbortSignal): Promise<IdentityResponse> {
  const session = await restoreSession(AbortSignal.any([signal, AbortSignal.timeout(15_000)]));
  signal.throwIfAborted();
  if (
    session.data.status !== "active" ||
    !isUuid(session.data.userId) ||
    !isUuid(session.meta.sessionId) ||
    sessionLifetime(session) <= 0
  )
    throw new RecordsError("会话已失效，请重新登录。", 401);
  return session;
}

function sessionLifetime(session: IdentityResponse): number {
  return Date.parse(session.meta.sessionExpiresAt) - Date.parse(session.meta.serverTime);
}

async function childDirectory(signal: AbortSignal): Promise<readonly Child[]> {
  const children = new Map<string, Child>();
  const seen = new Set<string>();
  let cursor: string | null = null;
  do {
    const page = await listChildren("", cursor, signal);
    signal.throwIfAborted();
    for (const child of page.data) {
      if (child.status === "active" && isUuid(child.childId))
        children.set(child.childId.toLowerCase(), child);
    }
    cursor = page.meta.hasMore ? page.meta.nextCursor : null;
    if (cursor) {
      if (seen.has(cursor)) throw new RecordsError("儿童列表分页无法核对，请重试。");
      seen.add(cursor);
    }
  } while (cursor);
  return [...children.values()];
}

type AccessAction = "retry" | "reselect" | "sign-in" | null;

interface ActiveChild {
  readonly childId: string;
  readonly dates: Intl.DateTimeFormat;
  readonly nickname: string;
  readonly requesterId: string;
}

class ExpressionRecordsPage {
  private readonly picker = element("child-picker");
  private readonly select = element<HTMLSelectElement>("record-child");
  private readonly back = element<HTMLAnchorElement>("records-back");
  private readonly accessCard = element("access-card");
  private readonly accessNotice = element("access-notice");
  private readonly detail: RecordDetail;
  private readonly list: RecordList;
  private readonly exporter: RecordExport;
  private request: AbortController | null = null;
  private session: IdentityResponse | null = null;
  private expiry: number | null = null;
  private children: readonly Child[] = [];
  private activeChild: ActiveChild | null = null;

  constructor() {
    this.exporter = new RecordExport({
      denied: (error) => this.denied(error),
      session: (signal) => this.verifySession(signal),
    });
    this.detail = new RecordDetail({
      denied: (error) => this.denied(error),
      csrf: async (signal) => (await this.verifySession(signal)).meta.csrfToken,
      saved: () => {
        this.list.refresh("已保存修订。");
        element("list-status").focus();
      },
      deleted: () => {
        this.list.refresh("已删除表达记录。");
        element("list-status").focus();
      },
    });
    this.list = new RecordList(
      (row, opener) => {
        const child = this.activeChild;
        if (child && sameId(row.childId, child.childId))
          this.detail.open(row, opener, child.dates, child.requesterId);
      },
      (error) => this.denied(error),
    );
    this.select.addEventListener("change", () => {
      if (this.select.value) void this.choose(this.select.value);
    });
    element("access-retry").addEventListener("click", () => void this.boot());
    element("choose-another").addEventListener("click", () => {
      this.writeLocation(null);
      void this.boot();
    });
    window.addEventListener("popstate", () => void this.boot());
    window.addEventListener("pagehide", () => {
      this.clear();
      this.showAccess("正在核对儿童与会话…");
    });
    window.addEventListener("pageshow", (event) => {
      if (event.persisted) void this.boot();
    });
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) this.detail.stopAudio();
    });
    void this.boot();
  }

  private begin(): AbortController {
    this.request?.abort();
    const request = new AbortController();
    this.request = request;
    return request;
  }

  private clearSelection(): void {
    this.activeChild = null;
    this.detail.close();
    this.exporter.bind(null);
    this.list.bind(null);
    this.renderBack();
  }

  private renderBack(): void {
    const childId = this.activeChild?.childId;
    const fromHome = fromGuardianHome(location.search);
    const childrenPath = childId ? `/children?childId=${encodeURIComponent(childId)}` : "/children";
    this.back.href = fromHome ? guardianHomePath(childId) : childrenPath;
    this.back.setAttribute("aria-label", fromHome ? "返回「我的」" : "返回孩子管理");
  }

  private clear(): void {
    this.request?.abort();
    this.request = null;
    this.clearSelection();
    this.session = null;
    if (this.expiry !== null) window.clearTimeout(this.expiry);
    this.expiry = null;
    this.children = [];
    this.picker.hidden = true;
    this.select.replaceChildren();
  }

  private showAccess(message: string, action: AccessAction = null): void {
    this.accessCard.hidden = !message;
    notice(this.accessNotice, message);
    element("access-retry").hidden = action === null;
    element("choose-another").hidden = action !== "reselect";
    element("access-sign-in").hidden = action !== "sign-in";
  }

  private denied(error: unknown): boolean {
    if (
      !(
        error instanceof AccountError ||
        error instanceof ChildrenError ||
        error instanceof GrantError ||
        error instanceof RecordsError
      ) ||
      !isAccessError(error.status)
    )
      return false;
    this.clear();
    if (error.status === 401) {
      this.showAccess("会话已失效，请重新登录。", "sign-in");
    } else {
      this.showAccess(
        error.status === 403 ? "当前账号无法访问所选内容。" : "当前账号找不到所选儿童或记录。",
        "reselect",
      );
    }
    this.accessNotice.focus();
    return true;
  }

  private rememberSession(session: IdentityResponse): void {
    this.session = session;
    if (this.expiry !== null) window.clearTimeout(this.expiry);
    this.expiry = window.setTimeout(
      () => this.denied(new RecordsError("会话已到期。", 401)),
      Math.min(sessionLifetime(session), 2_147_483_647),
    );
  }

  private async verifySession(signal: AbortSignal): Promise<IdentityResponse> {
    const previous = this.session;
    const current = await sessionFor(signal);
    if (
      !previous ||
      !sameId(previous.meta.sessionId, current.meta.sessionId) ||
      !sameId(previous.data.userId, current.data.userId)
    )
      throw new RecordsError("账号会话已经变化，请重新核对。", 401);
    this.rememberSession(current);
    return current;
  }

  private writeLocation(childId: string | null): void {
    const url = new URL(location.href);
    if (childId) url.searchParams.set("childId", childId);
    else url.searchParams.delete("childId");
    history.replaceState(history.state, "", url);
  }

  private async boot(): Promise<void> {
    this.clear();
    const request = this.begin();
    this.showAccess("正在核对儿童与会话…");
    const signal = request.signal;
    try {
      const requested = locationChild();
      const session = await sessionFor(signal);
      if (this.request !== request) return;
      this.rememberSession(session);
      const children = await childDirectory(signal);
      if (this.request !== request) return;
      const initial = requested ?? (children.length === 1 ? (children[0]?.childId ?? null) : null);
      if (initial && !children.some((item) => sameId(item.childId, initial)))
        throw new RecordsError("未找到可访问的儿童。", 404);
      this.children = children;
      const prompt = new Option("请选择儿童", "", false, true);
      prompt.disabled = true;
      this.select.replaceChildren(prompt);
      for (const child of children)
        this.select.add(new Option(`当前儿童 · ${child.nickname}`, child.childId.toLowerCase()));
      this.picker.hidden = children.length === 0;
      if (initial) await this.choose(initial.toLowerCase(), false);
      else if (children.length) this.showAccess("请选择儿童查看表达记录。");
      else this.showAccess("当前账号没有可选择的儿童。", "retry");
    } catch (error) {
      if (this.request !== request || this.denied(error)) return;
      this.showAccess("暂时无法核对儿童与会话，请重试。", "retry");
    }
  }

  private async choose(childId: string, recheck = true): Promise<void> {
    const previous = this.session;
    if (!previous || !this.children.some((child) => sameId(child.childId, childId))) return;
    const request = this.begin();
    this.clearSelection();
    this.select.value = childId;
    this.writeLocation(childId);
    this.showAccess("正在核对所选儿童…");
    const signal = request.signal;
    try {
      const session = recheck ? await this.verifySession(signal) : previous;
      if (this.request !== request) return;
      const [{ data: child }, { data: family }] = await Promise.all([
        readChild(childId, signal),
        readGrantManagementContext(childId, session.data.userId, signal),
      ]);
      if (this.request !== request) return;
      if (child.dataOrigin !== family.dataOrigin)
        throw new RecordsError("儿童档案与家庭信息无法核对。");
      const option = this.select.selectedOptions[0];
      if (option) option.textContent = `当前儿童 · ${child.nickname}`;
      const selection = {
        childId,
        dates: datesIn(family.timezone),
        nickname: child.nickname,
        requesterId: session.data.userId,
      };
      this.activeChild = selection;
      this.renderBack();
      this.showAccess("");
      this.list.bind(selection);
      this.exporter.bind({
        childId,
        nickname: selection.nickname,
        requesterId: session.data.userId,
      });
    } catch (error) {
      if (this.request !== request || this.denied(error)) return;
      this.showAccess("暂时无法读取所选儿童，请重试。", "retry");
    }
  }
}

new ExpressionRecordsPage();
