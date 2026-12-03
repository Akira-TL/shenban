import "@fontsource-variable/noto-sans-sc";
import { AccountError, restoreSession } from "../account/api.ts";
import { isErrorResponse } from "../account/contracts.ts";
import { isTimestamp, isUuid } from "../grants/api/primitives.ts";
import { object } from "../plans/contracts.ts";
import { reloadablePage, sessionLifetime } from "../training-delivery/page.ts";
import "./style.css";

export { isTimestamp, isUuid, object };

export type Guard<T> = (input: unknown) => input is T;

export interface Project {
  readonly projectId: string;
  readonly orgId: string;
  readonly name: string;
  readonly actions: readonly string[];
}

export interface Workspace {
  readonly project: Project;
  readonly signal: AbortSignal;
  readonly request: <T>(path: string, guard: Guard<T>, write?: Write) => Promise<Reply<T>>;
  readonly message: (message: string, isError?: boolean) => void;
  readonly fail: (error: unknown) => void;
}

interface Reply<T> {
  readonly data: T;
  readonly cursor: string | null;
}

interface Write {
  readonly body?: object;
  readonly key?: string;
  readonly status?: number;
}

export class OpsError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code?: string,
  ) {
    super(message);
  }
}

function isProject(value: unknown): value is Project {
  return (
    object(value) &&
    isUuid(value.projectId) &&
    isUuid(value.orgId) &&
    typeof value.name === "string" &&
    listOf(value.actions, isText)
  );
}

export function isText(value: unknown): value is string {
  return typeof value === "string" && !!value.trim();
}

export function isCount(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

export function listOf<T>(value: unknown, guard: Guard<T>): value is T[] {
  return Array.isArray(value) && value.every(guard);
}

export function optional<T>(value: unknown, guard: Guard<T>): value is T | null {
  return value === null || guard(value);
}

async function request<T>(
  path: string,
  signal: AbortSignal,
  csrf: string,
  guard: Guard<T>,
  write?: Write,
): Promise<Reply<T>> {
  const headers = new Headers({ Accept: "application/json" });
  if (write) {
    headers.set("X-CSRF-Token", csrf);
    if (write.body) headers.set("Content-Type", "application/json");
    if (write.key) headers.set("Idempotency-Key", write.key);
  }
  const response = await fetch("/api/v1" + path, {
    method: write ? "POST" : "GET",
    headers,
    ...(write?.body ? { body: JSON.stringify(write.body) } : {}),
    credentials: "same-origin",
    mode: "same-origin",
    cache: "no-store",
    redirect: "error",
    signal: AbortSignal.any([signal, AbortSignal.timeout(45000)]),
  });
  signal.throwIfAborted();
  const raw: unknown = await response.json().catch(() => null);
  signal.throwIfAborted();
  if (response.status !== (write?.status ?? 200)) {
    const error = isErrorResponse(raw) ? raw.error : null;
    throw new OpsError(error?.message ?? "运营服务暂时不可用。", response.status, error?.code);
  }
  if (
    !object(raw) ||
    !object(raw.meta) ||
    !isUuid(raw.meta.requestId) ||
    response.headers.get("X-Request-ID") !== raw.meta.requestId ||
    !guard(raw.data)
  )
    throw new OpsError("服务回复暂不能核对，请重新读取。", 0);
  const cursor = raw.meta.nextCursor ?? null;
  if ((cursor !== null && !isUuid(cursor)) || raw.meta.hasMore !== (cursor !== null)) {
    throw new OpsError("无法核对下一页位置。", 0);
  }
  return { data: raw.data, cursor };
}

export function query(projectId: string, selected: Record<string, string> = {}): string {
  return "?" + new URLSearchParams({ projectId, ...selected });
}

export function when(value: string): string {
  return new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" }).format(
    new Date(value),
  );
}

export function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  text?: string,
  className?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

export function action(label: string, invoke: () => void, emphasis = false): HTMLButtonElement {
  const node = el("button", label, emphasis ? "ops-button ops-primary" : "ops-button");
  node.type = "button";
  node.addEventListener("click", invoke);
  return node;
}

export function field(label: string, input: HTMLElement): HTMLLabelElement {
  const node = el("label", label, "ops-field");
  node.append(input);
  return node;
}

export function anchor(label: string, path: string): HTMLAnchorElement {
  const link = el("a", label, "ops-button");
  link.href = path;
  return link;
}

export function select(options: ReadonlyArray<readonly [string, string]>): HTMLSelectElement {
  const node = el("select");
  for (const [value, label] of options) {
    const option = el("option", label);
    option.value = value;
    node.append(option);
  }
  return node;
}

export function panel(title: string): HTMLElement {
  const node = el("section", undefined, "ops-panel");
  node.append(el("h2", title));
  return node;
}

export function facts(entries: ReadonlyArray<readonly [string, string]>): HTMLDListElement {
  const node = el("dl", undefined, "ops-facts");
  for (const [label, value] of entries) node.append(el("dt", label), el("dd", value));
  return node;
}

export function table(headers: readonly string[]): {
  node: HTMLElement;
  rows: HTMLTableSectionElement;
} {
  const node = el("div", undefined, "ops-scroll");
  const grid = el("table");
  const header = el("thead");
  const row = el("tr");
  for (const label of headers) {
    const cell = el("th", label);
    cell.scope = "col";
    row.append(cell);
  }
  header.append(row);
  const rows = el("tbody");
  grid.append(header, rows);
  node.append(grid);
  return { node, rows };
}

export function appendRow(
  rows: HTMLTableSectionElement,
  values: ReadonlyArray<string | HTMLElement>,
): void {
  const row = el("tr");
  for (const value of values) {
    const cell = el("td");
    cell.append(value);
    row.append(cell);
  }
  rows.append(row);
}

export function confirmAction(
  title: string,
  callback: (reason: string | null) => void,
  reasonLabel?: string,
  required = false,
): void {
  const dialog = el("dialog");
  const heading = el("h2", title);
  heading.id = "ops-confirm-" + crypto.randomUUID();
  dialog.setAttribute("aria-labelledby", heading.id);
  const form = el("form");
  form.method = "dialog";
  const reason = el("textarea");
  reason.maxLength = 500;
  reason.required = required;
  if (reasonLabel) form.append(field(reasonLabel, reason));
  const buttons = el("div", undefined, "ops-actions");
  const submit = el("button", "确认", "ops-button ops-primary");
  submit.type = "submit";
  buttons.append(
    submit,
    action("取消", () => dialog.close()),
  );
  form.append(buttons);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const value = reason.value.trim();
    if (required && !value) return reason.focus();
    dialog.close();
    callback(value || null);
  });
  dialog.append(heading, form);
  document.body.append(dialog);
  dialog.addEventListener("close", () => dialog.remove(), { once: true });
  dialog.showModal();
}

export function errorText(error: unknown): string {
  if (error instanceof OpsError || error instanceof AccountError) return error.message;
  return navigator.onLine ? "请求结果尚待核对，可以重新读取。" : "当前离线，请联网后重试。";
}

export function denied(error: unknown): boolean {
  return (
    (error instanceof OpsError || error instanceof AccountError) &&
    [401, 403].includes(error.status)
  );
}

export function mountWorkspace(
  needed: string,
  load: (target: HTMLElement, workspace: Workspace) => void,
): void {
  const root = document.querySelector<HTMLElement>("#ops-content");
  const projects = document.querySelector<HTMLSelectElement>("#ops-project");
  const feedback = document.querySelector<HTMLElement>("#ops-message");
  const retry = document.querySelector<HTMLButtonElement>("#ops-reload");
  if (!root || !projects || !feedback || !retry) return;

  function message(text: string, isError = false): void {
    if (!feedback) return;
    feedback.hidden = !text;
    feedback.textContent = text;
    feedback.dataset.error = String(isError);
  }

  function reset(): void {
    root?.replaceChildren();
    for (const dialog of document.querySelectorAll("body > dialog")) dialog.remove();
    if (projects) projects.disabled = true;
    message("正在核对项目权限…");
  }

  function fail(error: unknown): void {
    if (denied(error)) reset();
    message(errorText(error), true);
  }

  const reload = reloadablePage(reset, async (pageSignal) => {
    let signal = pageSignal;
    try {
      const { meta } = await restoreSession(pageSignal);
      signal = sessionLifetime(meta, pageSignal, () =>
        fail(new OpsError("登录已过期，请重新验证账号。", 401)),
      );
      const call = <T>(path: string, guard: Guard<T>, write?: Write) =>
        request(path, signal, meta.csrfToken, guard, write);
      const reply = await call("/ops/projects", (value): value is Project[] =>
        listOf(value, isProject),
      );
      const visible = reply.data.filter((project) => project.actions.includes(needed));
      const selections = new URLSearchParams(location.search).getAll("projectId");
      const project =
        selections.length === 0
          ? visible.length === 1
            ? visible[0]
            : undefined
          : visible.find((item) => item.projectId === selections[0]);
      projects.replaceChildren(
        ...visible.map((item) => {
          const option = el("option", item.name);
          option.value = item.projectId;
          return option;
        }),
      );
      projects.disabled = !visible.length;
      if (!project || selections.length > 1) {
        projects.selectedIndex = -1;
        message(visible.length ? "请选择当前有权访问的项目。" : "当前账号没有可访问的项目。", true);
        return;
      }
      projects.value = project.projectId;
      for (const nav of document.querySelectorAll<HTMLAnchorElement>("a[data-ops-link]")) {
        const path = nav.dataset.opsLink;
        if (path) nav.href = path + query(project.projectId);
      }
      message("");
      load(root, { project, signal, request: call, message, fail });
    } catch (error: unknown) {
      if (!signal.aborted) fail(error);
    }
  });
  projects.addEventListener("change", () => {
    history.replaceState(null, "", location.pathname + query(projects.value));
    reload();
  });
  retry.addEventListener("click", reload);
  window.addEventListener("popstate", reload);
  reload();
}

export class OperationKeys {
  private readonly keys = new Map<string, string>();

  get(action: string, body: object): string {
    const identifier = action + JSON.stringify(body);
    let key = this.keys.get(identifier);
    if (!key) {
      key = crypto.randomUUID();
      this.keys.set(identifier, key);
    }
    return key;
  }

  clear(): void {
    this.keys.clear();
  }
}
