import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { test, type TestContext } from "node:test";
import { setImmediate } from "node:timers/promises";
import { deferredResponse, ids, metadata, response } from "../src/grants/api/tests/fixtures.ts";
import {
  fromGuardianHome,
  guardianHomePath,
  privacyEntryPath,
  privacyReturnPath,
  readPrivacyEntry,
} from "../src/guardian-home/routes.ts";
import "../src/grants/controller/test-loader.ts";

const { child, defaultResponse, errorResponse, identity, MemoryStorage, pathOf, setupFamily } =
  await import("../src/grants/controller/testing.ts");

class Control extends EventTarget {
  readonly dataset: DOMStringMap = {};
  readonly attributes = new Map<string, string>();
  readonly classList = { toggle: () => false };
  children: Control[] = [];
  value = "";
  href = "";
  textContent = "";
  innerHTML = "";
  open = false;
  disabled = false;
  hidden = false;

  get selectedOptions(): Control[] {
    return this.children.filter((child) => child.value === this.value);
  }

  append(...children: Control[]): void {
    this.children.push(...children);
  }

  add(child: Control): void {
    this.append(child);
  }

  replaceChildren(...children: Control[]): void {
    this.children = children;
  }

  setAttribute(name: string, value: string): void {
    this.attributes.set(name, value);
  }

  removeAttribute(name: string): void {
    this.attributes.delete(name);
    if (name === "href") this.href = "";
  }

  querySelectorAll(): Control[] {
    return [];
  }

  querySelector(): null {
    return null;
  }

  closest(selector: string): Control | null {
    return selector === "#children-app button[data-action]" ? this : null;
  }

  close(): void {
    this.open = false;
  }

  focus(): void {}
  reset(): void {}
}

class TestOption extends Control {
  constructor(text: string, value: string) {
    super();
    this.textContent = text;
    this.value = value;
  }
}

function loadPageStyles(t: TestContext): void {
  const css = registerHooks({
    load(url, context, next) {
      if (url.endsWith(".css")) return { format: "module", shortCircuit: true, source: "" };
      return next(url, context);
    },
  });
  t.after(() => css.deregister());
}

function browser(
  t: TestContext,
  path: string,
  reply: (path: string) => Response | Promise<Response> | undefined,
) {
  loadPageStyles(t);
  const location = Object.assign(new URL(path, "http://localhost"), {
    assign: t.mock.fn((_path: string) => {}),
  });
  const history = {
    state: null,
    length: 2,
    back: t.mock.fn(),
    replaceState(_state: unknown, _title: string, path: string | URL) {
      location.href = new URL(path, location).href;
    },
  };
  const controls = new Map<string, Control>();
  const control = (id: string) => {
    const node = controls.get(id) ?? new Control();
    controls.set(id, node);
    return node;
  };
  const document = Object.assign(new EventTarget(), {
    hidden: false,
    referrer: "",
    createDocumentFragment: () => new Control(),
    getElementById: control,
    querySelector: (selector: string) =>
      selector === "#children-app" || selector === ".parent-tabs" ? control(selector) : null,
    querySelectorAll: () => [],
  });
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const window = Object.assign(new EventTarget(), { setTimeout, clearTimeout });
  const globals = {
    document,
    window,
    location,
    history,
    navigator: { onLine: true },
    localStorage: new MemoryStorage(),
    Element: Control,
    HTMLElement: Control,
    HTMLAnchorElement: Control,
    HTMLButtonElement: Control,
    HTMLDialogElement: Control,
    HTMLDListElement: Control,
    HTMLFieldSetElement: Control,
    HTMLFormElement: Control,
    HTMLHeadingElement: Control,
    HTMLInputElement: Control,
    HTMLLabelElement: Control,
    HTMLOListElement: Control,
    HTMLParagraphElement: Control,
    HTMLSelectElement: Control,
    HTMLUListElement: Control,
    Option: TestOption,
    BroadcastChannel: undefined,
  };
  const saved = Object.keys(globals).map(
    (key) => [key, Object.getOwnPropertyDescriptor(globalThis, key)] as const,
  );
  for (const [key, value] of Object.entries(globals)) {
    Object.defineProperty(globalThis, key, { configurable: true, value });
  }
  t.mock.method(
    globalThis,
    "fetch",
    async (input: RequestInfo | URL) => reply(pathOf(input)) ?? defaultResponse(input),
  );
  t.after(() => {
    window.dispatchEvent(new Event("pagehide"));
    for (const [key, descriptor] of saved) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor);
      else Reflect.deleteProperty(globalThis, key);
    }
  });
  return { control, document, history, location, window };
}

test("我的页面路径按儿童标识生成，入口来源必须唯一", () => {
  assert.equal(guardianHomePath(), "/parent/me");
  assert.equal(guardianHomePath(null), "/parent/me");
  assert.equal(guardianHomePath(ids.child), `/parent/me?childId=${ids.child}`);
  assert.equal(fromGuardianHome(`?childId=${ids.child}&source=HME`), true);
  for (const search of [
    "",
    "?source=hme",
    "?source=H07",
    "?source=HME&source=HME",
    "?source=C01&source=HME",
  ]) {
    assert.equal(fromGuardianHome(search), false, search);
  }
});

test("我的页面仅将已核对的儿童带回家长首页", async (t) => {
  let signedIn = true;
  let guardianChildIds = identity.data.guardianChildIds;
  const page = browser(t, `/parent/me?childId=${ids.child}`, (path) => {
    if (path !== "/api/v1/me") return undefined;
    return signedIn
      ? response({ ...identity, data: { ...identity.data, guardianChildIds } })
      : errorResponse(401);
  });
  await import("../src/guardian-home/main.ts");
  const overview = page.control("home-overview");
  const navigation = page.control("home-navigation");
  const family = page.control("home-family");
  const picker = page.control("home-child");
  assert.equal(navigation.hidden, true);
  assert.equal(overview.href, "");

  await setImmediate();
  assert.equal(navigation.hidden, false);
  assert.equal(overview.href, `/parent?childId=${ids.child}`);
  assert.equal(page.control("home-plans").href, `/parent/training?childId=${ids.child}&source=HME`);

  picker.value = ids.other;
  picker.dispatchEvent(new Event("change"));
  assert.equal(overview.href, "");
  await setImmediate();
  assert.equal(overview.href, `/parent?childId=${ids.other}`);

  guardianChildIds = [ids.child];
  page.window.dispatchEvent(new Event("focus"));
  await setImmediate();
  assert.equal(overview.href, "/parent");
  assert.equal(
    picker.children.some((option) => option.value === ids.other),
    false,
  );
  assert.equal(page.control("home-family-title").textContent, "家庭管理");
  assert.equal(page.control("home-plans").href, "");

  signedIn = false;
  page.location.search = `?childId=${ids.child}&role=guardian`;
  page.window.dispatchEvent(new Event("popstate"));
  await setImmediate();
  assert.equal(overview.href, "");
  assert.equal(navigation.hidden, true);
  assert.equal(family.hidden, true);
  assert.equal(picker.children.length, 0);
  assert.equal(page.control("home-deletion-open").hidden, true);
});

test("H02 切换中的旧儿童及失权儿童不进入我的页面", async (t) => {
  const second = deferredResponse();
  let denyFirst = false;
  const page = browser(t, `/children?childId=${ids.child}&source=HME`, (path) => {
    if (path === `/api/v1/children/${ids.other}`) return second.promise;
    if (denyFirst && path === `/api/v1/children/${ids.child}`) return errorResponse(403);
    return undefined;
  });
  await import("../src/children/main.ts");
  const click = (action: string, childId?: string) => {
    const target = new Control();
    Object.assign(target.dataset, { action, childId });
    page.document.dispatchEvent(
      Object.defineProperty(new Event("click"), "target", { value: target }),
    );
  };
  const back = () => {
    click("back");
    return page.location.assign.mock.calls.at(-1)?.arguments[0];
  };
  assert.equal(back(), "/parent/me");
  await setImmediate();
  assert.equal(back(), `/parent/me?childId=${ids.child}`);
  assert.ok(page.control("#children-app").innerHTML.includes(`/family?childId=${ids.child}`));
  assert.ok(page.control("#children-app").innerHTML.includes(`/?childId=${ids.child}`));

  click("select", ids.other);
  assert.equal(page.location.searchParams.get("source"), "HME");
  assert.equal(back(), "/parent/me");
  second.resolve(response({ data: child(ids.other), meta: { ...metadata, revision: 1 } }));
  await setImmediate();
  assert.equal(back(), `/parent/me?childId=${ids.other}`);

  denyFirst = true;
  click("select", ids.child);
  await setImmediate();
  assert.equal(back(), "/parent/me");
  page.location.search = "?source=HME&source=HME";
  click("back");
  assert.equal(page.history.back.mock.callCount(), 1);
});

test("H07 使用已核对的语音档案儿童，保留采集入口", async (t) => {
  let denied = false;
  const page = browser(t, `/recognition-profile?childId=${ids.child}&source=HME`, (path) => {
    if (path.endsWith("/recognition-profile")) {
      return denied ? errorResponse(403) : response({ data: null, meta: metadata });
    }
    return undefined;
  });
  await import("../src/recognition-profile/main.ts");
  const back = page.control("profile-back");
  assert.equal(back.href, "/parent/me");
  await setImmediate();
  assert.equal(back.href, `/parent/me?childId=${ids.child}`);
  assert.equal(
    page.control("profile-collect").href,
    `/recognition-collection?childId=${ids.child}&source=H07`,
  );

  const picker = page.control("profile-child");
  picker.value = ids.other;
  picker.dispatchEvent(new Event("change"));
  assert.equal(page.location.searchParams.get("source"), "HME");
  assert.equal(back.href, "/parent/me");
  await setImmediate();
  assert.equal(back.href, `/parent/me?childId=${ids.other}`);
  denied = true;
  page.window.dispatchEvent(new Event("focus"));
  await setImmediate();
  assert.equal(back.href, "/parent/me");

  denied = false;
  page.location.search = `?childId=${ids.child}&source=H07&source=HME`;
  page.window.dispatchEvent(new Event("popstate"));
  await setImmediate();
  assert.equal(back.href, `/children?childId=${ids.child}`);
});

test("删除影响入口按预定来源及已核对的儿童返回", () => {
  assert.equal(readPrivacyEntry("?privacyFrom=https%3A%2F%2Fforeign.test"), null);
  assert.equal(readPrivacyEntry("?privacyFrom=H02&privacyFrom=H07"), null);
  const children = new URL(privacyEntryPath(ids.child, "H02", true), "http://local.test");
  const entry = readPrivacyEntry(children.search);
  assert.deepEqual(entry, { page: "H02", fromHome: true });
  if (!entry) throw new Error("孩子管理入口应可读");
  assert.equal(privacyReturnPath(entry, ids.child), `/children?childId=${ids.child}&source=HME`);
  assert.equal(privacyReturnPath(entry, null), "/children?source=HME");
  assert.equal(
    privacyReturnPath({ page: "H07", fromHome: false }, ids.child),
    `/recognition-profile?childId=${ids.child}`,
  );
});

test("H08 切换儿童或表达记录失权时同步更新返回地址", async (t) => {
  let denied = false;
  const page = browser(t, `/expression-records?childId=${ids.child}&source=HME`, (path) => {
    if (path.endsWith("/expression-records")) {
      return denied ? errorResponse(403) : response({ data: [], meta: metadata });
    }
    return undefined;
  });
  await import("../src/expression-records/main.ts");
  const back = page.control("records-back");
  assert.equal(back.href, "/parent/me");
  assert.equal(back.attributes.get("aria-label"), "返回「我的」");
  await setImmediate();
  assert.equal(back.href, `/parent/me?childId=${ids.child}`);

  const picker = page.control("record-child");
  picker.value = ids.other;
  picker.dispatchEvent(new Event("change"));
  assert.equal(page.location.searchParams.get("source"), "HME");
  assert.equal(back.href, "/parent/me");
  await setImmediate();
  assert.equal(back.href, `/parent/me?childId=${ids.other}`);
  denied = true;
  page.control("load-records").dispatchEvent(new Event("click"));
  await setImmediate();
  assert.equal(back.href, "/parent/me");

  denied = false;
  page.location.search = `?childId=${ids.child}&source=HME&source=HME`;
  page.window.dispatchEvent(new Event("popstate"));
  await setImmediate();
  assert.equal(back.href, `/children?childId=${ids.child}`);
});

async function familyNavigation(
  t: TestContext,
  prepare: (destination: string) => Promise<boolean>,
) {
  loadPageStyles(t);
  const { workspace } = await setupFamily(t);
  const { FamilyActions } = await import("../src/grants/controller/actions.ts");
  const assign = t.mock.fn((_path: string) => {});
  Object.defineProperty(location, "assign", { value: assign });
  type Host = ConstructorParameters<typeof FamilyActions>[0];
  const host: Pick<Host, "workspace" | "prepare"> = { workspace, prepare };
  const actions = new FamilyActions(host as Host);
  const click = async (action: string, destination?: string) => {
    const button: Pick<HTMLElement, "dataset"> = { dataset: { action, destination } };
    const previous = assign.mock.callCount();
    await actions.handle(button as HTMLElement);
    return assign.mock.calls[previous]?.arguments[0];
  };
  return { workspace, click };
}

test("H09 经离页确认后按当前授权返回我的页面或孩子管理", async (t) => {
  let leave = false;
  const prepare = t.mock.fn(async () => leave);
  const { workspace, click } = await familyNavigation(t, prepare);
  const back = () => click("back");

  location.search = `?childId=${ids.child}&source=HME`;
  assert.equal(await back(), undefined);
  assert.equal(prepare.mock.callCount(), 1);
  leave = true;
  assert.equal(await back(), `/parent/me?childId=${ids.child}`);

  const switching = workspace.selectChild(ids.other, true);
  assert.equal(await back(), "/parent/me");
  await switching;
  assert.equal(new URLSearchParams(location.search).get("source"), "HME");
  assert.equal(await back(), `/parent/me?childId=${ids.other}`);
  location.search = `?childId=${ids.other}&source=HME&source=HME`;
  assert.equal(await back(), `/children?childId=${ids.other}`);

  location.search = `?childId=${ids.other}&source=HME`;
  workspace.suspend("forbidden");
  assert.equal(await back(), "/parent/me");
});

test("H09 底栏我的按监护会话和已核对儿童导航，账号按钮仍进入账号页", async (t) => {
  let leave = false;
  const { workspace, click } = await familyNavigation(t, async () => leave);
  const profile = () => click("navigate", "profile");
  const recipient = `subjectType=person&subjectId=${ids.subject}&orgId=${ids.org}`;
  const account = (childId: string) =>
    `/account?next=${encodeURIComponent(`/family?childId=${childId}&${recipient}`)}`;

  location.search = `?childId=${ids.other}&${recipient}`;
  assert.equal(await profile(), undefined);
  leave = true;
  assert.equal(await profile(), `/parent/me?childId=${ids.child}`);
  assert.equal(await click("account"), account(ids.child));

  const switching = workspace.selectChild(ids.other, true);
  assert.equal(await profile(), "/parent/me");
  await switching;
  assert.equal(await profile(), `/parent/me?childId=${ids.other}`);

  assert.ok(workspace.session);
  workspace.observe(workspace.session.meta.sessionExpiresAt);
  assert.equal(await profile(), account(ids.other));

  workspace.suspend("signed-out");
  assert.equal(await profile(), account(ids.other));
});
