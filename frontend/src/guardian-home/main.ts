import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/duotone/style.css";
import "@phosphor-icons/web/bold/style.css";
import "./style.css";
import "./deletion-style.css";
import { AccountError } from "../account/api.ts";
import { parseChildSelection } from "../child-context/selection.ts";
import { isUuid } from "../grants/api/primitives.ts";
import { bindParentBack, mountParentTabs } from "../parent-navigation/index.ts";
import { readGuardianHome, type GuardianHome } from "./access.ts";
import { GuardianAudit } from "./audit.ts";
import { DeletionDialog } from "./deletion-dialog.ts";
import { guardianHomePath, readPrivacyEntry } from "./routes.ts";
import type { PrivacyEntry } from "./routes.ts";

function control<T extends HTMLElement>(id: string, type: new () => T): T {
  const node = document.getElementById(`home-${id}`);
  if (!(node instanceof type)) throw new Error(`家长管理页缺少必要控件：${id}`);
  return node;
}

const page = control("page", HTMLElement);
const account = control("account", HTMLAnchorElement);
const family = control("family", HTMLElement);
const familyTitle = control("family-title", HTMLHeadingElement);
const empty = control("family-empty", HTMLParagraphElement);
const childLabel = control("child-label", HTMLLabelElement);
const childSelect = control("child", HTMLSelectElement);
const navigation = control("navigation", HTMLElement);
const overview = control("overview", HTMLAnchorElement);
const messages = control("messages", HTMLAnchorElement);
const manageChild = control("children", HTMLAnchorElement);
const childLinks = [
  { element: control("profile", HTMLAnchorElement), target: "/recognition-profile" },
  { element: control("plans", HTMLAnchorElement), target: "/parent/training" },
  { element: control("records", HTMLAnchorElement), target: "/expression-records" },
  { element: control("grants", HTMLAnchorElement), target: "/family" },
] as const;
const feedback = control("feedback", HTMLElement);
const message = control("message", HTMLParagraphElement);
const retry = control("retry", HTMLButtonElement);
const audit = new GuardianAudit({
  trigger: control("audit-open", HTMLButtonElement),
  dialog: control("audit-dialog", HTMLDialogElement),
  message: control("audit-message", HTMLParagraphElement),
  list: control("audit-list", HTMLOListElement),
  more: control("audit-more", HTMLButtonElement),
});
const deletion = new DeletionDialog(
  {
    trigger: control("deletion-open", HTMLButtonElement),
    dialog: control("deletion-dialog", HTMLDialogElement),
    form: control("deletion-form", HTMLFormElement),
    scopeOptions: control("deletion-scope-options", HTMLFieldSetElement),
    scopeHint: control("deletion-scope-hint", HTMLParagraphElement),
    subject: control("deletion-subject", HTMLSelectElement),
    subjectLabel: control("deletion-subject-label", HTMLLabelElement),
    submit: control("deletion-submit", HTMLButtonElement),
    close: control("deletion-close", HTMLButtonElement),
    message: control("deletion-message", HTMLParagraphElement),
    result: control("deletion-result", HTMLElement),
    inventory: control("deletion-inventory", HTMLDListElement),
    empty: control("deletion-empty", HTMLParagraphElement),
    review: control("deletion-review", HTMLUListElement),
  },
  () => void load(),
  {
    region: control("deletion-application", HTMLElement),
    form: control("deletion-request", HTMLFormElement),
    reason: control("deletion-reason", HTMLInputElement),
    credential: control("deletion-credential", HTMLInputElement),
    confirm: control("deletion-confirm", HTMLInputElement),
    submit: control("deletion-apply", HTMLButtonElement),
    receipt: control("deletion-receipt", HTMLParagraphElement),
    refresh: control("deletion-refresh", HTMLButtonElement),
    message: control("deletion-application-message", HTMLParagraphElement),
  },
  retireChild,
);

let reading: AbortController | null = null;
let expiry: ReturnType<typeof setTimeout> | undefined;
const channel =
  typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel("shenban.child-context");

function fromSearch(): string | null {
  const ids = new URLSearchParams(location.search).getAll("childId");
  return ids.length === 1 && isUuid(ids[0]) ? ids[0].toLowerCase() : null;
}

function openAt(childId: string | null): void {
  const href = guardianHomePath(childId);
  if (location.pathname + location.search !== href) history.replaceState(null, "", href);
}

function accountPath(childId: string | null): string {
  return "/account?" + new URLSearchParams({ next: guardianHomePath(childId) });
}

function retireChild(childId: string): void {
  const option = Array.from(childSelect.options).find((item) => item.value === childId);
  option?.remove();
  childLabel.hidden = childSelect.options.length < 2;
  empty.hidden = !childLabel.hidden;
  if (childId !== fromSearch()) return;
  childSelect.value = "";
  familyTitle.textContent = "家庭管理";
  overview.href = "/parent";
  messages.href = "/parent/messages";
  manageChild.href = link("/children", null);
  for (const { element } of childLinks) {
    element.hidden = true;
    element.removeAttribute("href");
  }
  account.href = accountPath(null);
  audit.bind(null);
  openAt(null);
  mountParentTabs("me", null);
}

function link(target: string, childId: string | null): string {
  const query = new URLSearchParams();
  if (childId !== null) query.set("childId", childId);
  query.set("source", "HME");
  return target + "?" + query;
}

function notice(text: string, canRetry = false): void {
  message.textContent = text;
  feedback.hidden = text.length === 0;
  retry.hidden = !canRetry;
}

function clear(): void {
  reading?.abort();
  reading = null;
  clearTimeout(expiry);
  deletion.bind(null);
  audit.bind(null);
  page.setAttribute("aria-busy", "false");
  navigation.hidden = family.hidden = true;
  familyTitle.textContent = "家庭管理";
  childSelect.replaceChildren();
  overview.removeAttribute("href");
  manageChild.removeAttribute("href");
  for (const { element } of childLinks) {
    element.hidden = true;
    element.removeAttribute("href");
  }
  account.href = accountPath(null);
  mountParentTabs("me");
}

function display(home: GuardianHome, requested: string | null, entry: PrivacyEntry | null): void {
  const childId = home.selected?.childId ?? null;
  familyTitle.textContent = home.selected ? `${home.selected.nickname}的家庭` : "家庭管理";
  childSelect.replaceChildren(
    new Option("请选择儿童", ""),
    ...home.children.map((child) => new Option(child.nickname, child.childId)),
  );
  childSelect.value = childId ?? "";
  childLabel.hidden = home.children.length === 0;
  empty.hidden = home.children.length !== 0;
  bindParentBack(overview, childId);
  messages.href = childId
    ? `/parent/messages?${new URLSearchParams({ childId })}`
    : "/parent/messages";
  manageChild.href = link("/children", childId);
  for (const { element, target } of childLinks) {
    if (home.canManage && childId !== null) {
      element.href = link(target, childId);
      element.hidden = false;
    }
  }
  account.href = accountPath(childId);
  audit.bind(home.canManage ? childId : null);
  deletion.bind({ preferredChild: requested, verifiedChild: childId, csrfToken: home.csrfToken });
  navigation.hidden = family.hidden = false;
  page.setAttribute("aria-busy", "false");
  if (requested !== null && childId === null) notice("当前儿童无法核对，请重新选择。");
  else if (childId && !home.canManage) notice("当前儿童的档案、记录及授权由主监护人管理。");
  else notice("");
  if (entry?.page !== "G01") openAt(childId);
  mountParentTabs("me", childId);
  if (entry) void deletion.open(entry);
}

async function load(publish = false): Promise<void> {
  const search = location.search;
  const requested = fromSearch();
  clear();
  if (document.hidden) return;
  if (!navigator.onLine) {
    notice("当前离线。联网后可重新读取孩子资料。", true);
    return;
  }
  const request = new AbortController();
  reading = request;
  page.setAttribute("aria-busy", "true");
  notice("正在核对账号和孩子资料…");
  const isCurrent = () => reading === request && location.search === search && !document.hidden;
  try {
    const signal = AbortSignal.any([request.signal, AbortSignal.timeout(30_000)]);
    const home = await readGuardianHome(requested, signal);
    if (!isCurrent()) return;
    display(home, requested, readPrivacyEntry(search));
    const childId = home.selected?.childId ?? null;
    if (publish && (childId !== null || requested === null))
      channel?.postMessage({ type: "child-selection", childId });
    expiry = setTimeout(
      () => {
        clear();
        notice("会话已到期，请通过账号重新登录。");
      },
      Math.min(home.expiresIn, 2_147_483_647),
    );
  } catch (error) {
    if (!isCurrent()) return;
    page.setAttribute("aria-busy", "false");
    const sessionProblem = error instanceof AccountError && [401, 403].includes(error.status);
    if (sessionProblem) notice(error.message);
    else notice("暂时无法核对家庭资料，请重新读取。", true);
  } finally {
    if (reading === request) reading = null;
  }
}

function select(childId: string | null, publish: boolean): void {
  if (childId === fromSearch()) return;
  openAt(childId);
  void load(publish);
}

childSelect.addEventListener("change", () => select(childSelect.value || null, true));
retry.addEventListener("click", () => void load());
channel?.addEventListener("message", (event: MessageEvent<unknown>) => {
  const choice = parseChildSelection(event.data);
  if (
    choice &&
    event.origin === location.origin &&
    (choice.childId === null || isUuid(choice.childId))
  )
    select(choice.childId?.toLowerCase() ?? null, false);
});
window.addEventListener("popstate", () => void load());
window.addEventListener("online", () => void load());
window.addEventListener("offline", () => void load());
window.addEventListener("focus", () => {
  if (!reading) void load();
});
window.addEventListener("pagehide", (event) => {
  clear();
  if (!event.persisted) channel?.close();
});
window.addEventListener("pageshow", (event) => {
  if (event.persisted && !reading) void load();
});
document.addEventListener("visibilitychange", () => {
  if (document.hidden) clear();
  else if (!reading) void load();
});
void load();
