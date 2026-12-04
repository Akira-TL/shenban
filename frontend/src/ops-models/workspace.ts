import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/duotone/style.css";
import "../plans/style.css";
import "./style.css";
import { AccountError, restoreSession } from "../account/api.ts";
import { roleNames, type IdentityResponse } from "../account/contracts.ts";
import { isObject, isUuid, sameId } from "../grants/api/primitives.ts";
import { sameSession } from "../plans/navigation.ts";
import { navigation, pathFor, type Page } from "./navigation.ts";

export { pathFor, type Page } from "./navigation.ts";

export interface Context {
  readonly orgId: string;
  readonly identity: IdentityResponse;
  readonly actions: readonly string[];
  readonly signal: AbortSignal;
  readonly root: HTMLElement;
  readonly notice: HTMLParagraphElement;
  readonly recover: (error: unknown) => boolean;
}

export interface Write {
  readonly method?: "POST" | "PATCH";
  readonly id: string;
  readonly body: object;
}

export class OpsError extends Error {
  constructor(
    message: string,
    readonly status = 0,
    readonly code = "",
  ) {
    super(message);
  }
}

export function message(error: unknown): string {
  return error instanceof OpsError || error instanceof AccountError
    ? error.message
    : "暂时无法核对服务状态，请稍后刷新。";
}

export async function request(context: Context, path: string, write?: Write) {
  const signal = AbortSignal.any([context.signal, AbortSignal.timeout(15_000)]);
  const headers = new Headers({ Accept: "application/json", "X-Organization-ID": context.orgId });
  if (write) {
    const current = await restoreSession(signal);
    if (!sameSession(current, context.identity))
      throw new OpsError("账号会话已更换，请重新进入。", 401);
    headers.set("X-CSRF-Token", current.meta.csrfToken);
    headers.set("Idempotency-Key", write.id);
    headers.set("Content-Type", "application/json");
  }
  const response = await fetch(`/api/v1${path}`, {
    method: write?.method ?? (write ? "POST" : "GET"),
    body: write ? JSON.stringify(write.body) : undefined,
    signal,
    headers,
    credentials: "same-origin",
    mode: "same-origin",
    cache: "no-store",
    redirect: "error",
  });
  const envelope: unknown = await response.json().catch(() => null);
  signal.throwIfAborted();
  if (!response.ok) {
    const error = isObject(envelope) ? envelope.error : null;
    throw new OpsError(
      isObject(error) && typeof error.message === "string" ? error.message : "运营服务暂不可用。",
      response.status,
      isObject(error) && typeof error.code === "string" ? error.code : "",
    );
  }
  if (!isObject(envelope) || !isObject(envelope.meta)) throw new OpsError("返回资料暂时无法核对。");
  return {
    data: envelope.data,
    cursor: typeof envelope.meta.nextCursor === "string" ? envelope.meta.nextCursor : null,
  };
}

export function writer(context: Context) {
  const operations = new Map<string, string>();
  return async (path: string, body: object, method: "POST" | "PATCH" = "POST") => {
    const intent = `${method}:${path}:${JSON.stringify(body)}`;
    const id = operations.get(intent) ?? crypto.randomUUID();
    operations.set(intent, id);
    try {
      const value = await request(context, path, { id, body, method });
      operations.delete(intent);
      return value.data;
    } catch (error) {
      if (
        error instanceof OpsError &&
        error.status >= 400 &&
        error.status < 500 &&
        error.status !== 429
      )
        operations.delete(intent);
      throw error;
    }
  };
}

export function element<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  text?: string,
  className?: string,
): HTMLElementTagNameMap[K] {
  const item = document.createElement(tag);
  if (text) item.textContent = text;
  if (className) item.className = className;
  return item;
}

export function icon(name: string): HTMLElement {
  const item = element("i", "", `ph-duotone ph-${name}`);
  item.setAttribute("aria-hidden", "true");
  return item;
}

export function row(...items: readonly Node[]): HTMLDivElement {
  const box = element("div", "", "ops-actions");
  box.append(...items);
  return box;
}

export function card(title: string): HTMLElement {
  const item = element("section", "", "plan-card ops-card");
  item.append(element("h2", title));
  return item;
}

export function button(label: string, click: () => void, primary = false): HTMLButtonElement {
  const item = element("button", label, primary ? "plan-button plan-primary" : "plan-button");
  item.type = "button";
  item.addEventListener("click", click);
  return item;
}

export function link(label: string, url: string): HTMLAnchorElement {
  const item = element("a", label, "plan-button");
  item.href = url;
  return item;
}

export function labelled(text: string, control: HTMLElement): HTMLLabelElement {
  const item = element("label", text, "ops-field");
  item.append(control);
  return item;
}

export function live(text = ""): HTMLParagraphElement {
  const item = element("p", text, "ops-note");
  item.setAttribute("role", "status");
  return item;
}

export function date(value: string): string {
  return new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" }).format(
    new Date(value),
  );
}

export function workspaceShell(target: HTMLElement, page: Page) {
  const shell = element("div", "", "ops-shell dashboard-shell");
  const sidebar = element("aside", "", "ops-sidebar dashboard-sidebar");
  const brand = element("a", "", "dashboard-brand");
  brand.append(icon("wave-sine"), "声伴");
  const nav = element("nav");
  nav.setAttribute("aria-label", "运营管理导航");
  const content = element("main", "", "ops-main dashboard-main");
  content.id = "ops-main";
  content.tabIndex = -1;
  const header = element("header", "", "ops-header");
  const heading = element("div");
  const role = element("p", "", "ops-note");
  heading.append(element("h1", navigation[page].label), role);
  const account = link("账号", "/account");
  account.prepend(icon("user-circle"));
  const actions = row(account);
  header.append(heading, actions);
  const root = element("div", "", "ops-content");
  const skip = element("a", "跳到主要内容", "plan-skip");
  skip.href = "#ops-main";
  sidebar.append(brand, nav);
  content.append(header, root);
  shell.append(sidebar, content);
  target.replaceChildren(skip, shell);

  function setLinks(destination: (page: Page) => string | undefined): void {
    brand.href = destination("overview") ?? navigation.overview.path;
    nav.replaceChildren(
      ...(Object.keys(navigation) as Page[]).map((key) => {
        const { icon: symbol, label } = navigation[key];
        const item = element("a");
        const href = destination(key);
        item.append(icon(symbol), element("span", label));
        if (href) item.href = href;
        else {
          item.setAttribute("role", "link");
          item.setAttribute("aria-disabled", "true");
        }
        if (key === page) item.setAttribute("aria-current", "page");
        return item;
      }),
    );
  }

  return { actions, role, root, setLinks };
}

export function mount(
  page: Page,
  permission: string,
  display: (context: Context) => void,
  placeholder?: (root: HTMLElement) => void,
): void {
  const target = document.getElementById("ops");
  if (!target) return;
  const { actions, role, root, setLinks } = workspaceShell(target, page);
  const picker = element("select");
  const label = labelled("当前机构", picker);
  label.hidden = true;
  actions.prepend(label);
  const notice = live();
  const signIn = link(
    "重新登录",
    `/account?${new URLSearchParams({ next: location.pathname + location.search })}`,
  );
  const retry = button("重新读取", () => void load());
  const feedback = row(notice, signIn, retry);
  feedback.classList.add("ops-access");
  root.before(feedback);
  let controller: AbortController | null = null;
  let expiry: ReturnType<typeof setTimeout> | undefined;

  function links(org?: string, canReadMembers = false): void {
    setLinks((key) => (key === "members" && !canReadMembers ? undefined : pathFor(key, org)));
  }
  function clearView(): void {
    role.textContent = "";
    label.hidden = true;
    picker.replaceChildren();
    links();
    clearContent();
  }

  function clearContent(): void {
    root.replaceChildren();
    placeholder?.(root);
  }

  async function load(): Promise<void> {
    clearTimeout(expiry);
    controller?.abort();
    const task = new AbortController();
    controller = task;
    retry.hidden = true;
    signIn.hidden = true;
    clearView();
    notice.textContent = "正在核对运营权限…";
    try {
      const identity = await restoreSession(
        AbortSignal.any([task.signal, AbortSignal.timeout(12_000)]),
      );
      if (task.signal.aborted) return;
      const now = Date.parse(identity.meta.serverTime);
      const memberships = identity.data.roles.includes("child")
        ? []
        : identity.data.memberships.filter(
            (item) =>
              item.status === "active" &&
              isUuid(item.orgId) &&
              item.actions.includes(permission) &&
              item.resources.some((resource) => sameId(resource, item.orgId)) &&
              Date.parse(item.expiresAt) > now,
          );
      if (!memberships.length) throw new OpsError("当前账号没有获准的运营机构范围。", 403);
      picker.replaceChildren(
        new Option("选择机构", ""),
        ...memberships.map(
          (member) => new Option(`机构 · ${member.orgId.slice(-8)}`, member.orgId),
        ),
      );
      label.hidden = false;
      const query = new URLSearchParams(location.search);
      const wanted = query.getAll("orgId");
      const member =
        wanted.length === 1
          ? memberships.find((item) => sameId(item.orgId, wanted[0] ?? ""))
          : wanted.length === 0 && memberships.length === 1
            ? memberships[0]
            : undefined;
      picker.value = member?.orgId ?? "";
      if (!member) {
        notice.textContent = wanted.length
          ? "指定的机构范围不可用，请重新选择。"
          : "请选择当前机构。";
        return;
      }
      const orgId = member.orgId;
      const canReadMembers = identity.data.memberships.some(
        (item) =>
          item.role === "admin" &&
          item.status === "active" &&
          sameId(item.userId, identity.data.userId) &&
          item.actions.includes("members.read") &&
          item.resources.some((resource) => sameId(resource, item.orgId)) &&
          Date.parse(item.expiresAt) > now,
      );
      role.textContent = roleNames[member.role];
      links(orgId, canReadMembers);
      history.replaceState(null, "", pathFor(page, orgId, query));
      notice.textContent = "";
      expiry = setTimeout(
        () => void load(),
        Math.min(
          2_147_483_647,
          Math.max(
            0,
            Math.min(Date.parse(member.expiresAt), Date.parse(identity.meta.sessionExpiresAt)) -
              now,
          ),
        ),
      );
      display({
        orgId,
        identity,
        actions: member.actions,
        signal: task.signal,
        root,
        notice,
        recover(error) {
          if (task.signal.aborted) return true;
          if (
            !(error instanceof OpsError || error instanceof AccountError) ||
            (error.status !== 401 && error.status !== 403)
          )
            return false;
          task.abort();
          clearContent();
          notice.textContent = message(error);
          retry.hidden = false;
          signIn.hidden = error.status !== 401;
          return true;
        },
      });
    } catch (error) {
      if (task.signal.aborted) return;
      notice.textContent = message(error);
      retry.hidden = false;
      signIn.hidden =
        !(error instanceof OpsError || error instanceof AccountError) || error.status !== 401;
    }
  }

  picker.addEventListener("change", () => {
    history.replaceState(null, "", pathFor(page, picker.value || undefined));
    void load();
  });
  window.addEventListener("popstate", () => void load());
  window.addEventListener("pagehide", () => {
    clearTimeout(expiry);
    controller?.abort();
    clearView();
  });
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) void load();
  });
  void load();
}
