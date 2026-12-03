import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/bold/style.css";
import "./styles.css";
import { watchOfflineInvalidation } from "../child-context/offline-access.ts";
import { parseChildSelection } from "../child-context/selection.ts";
import { isUuid, sameId } from "../grants/api/primitives.ts";
import { fromGuardianHome, guardianHomePath, privacyEntryPath } from "../guardian-home/routes.ts";
import { parentCollectionPath } from "../recognition-collection/routes.ts";
import type { SessionMetadata } from "../account/contracts.ts";
import { childChoices, guardianSession, problem, sessionLifetime } from "./access.ts";
import { ProfileError, readProfile, writeProfile } from "./api.ts";
import type { RecognitionProfile, ToggleOperation } from "./api.ts";
import { profileChildId, recognitionProfilePath } from "./routes.ts";
import { canEnable, controls, showChildren, showProfile } from "./view.ts";

interface Binding {
  readonly childId: string;
  readonly sessionId: string;
  readonly profile: RecognitionProfile | null;
}

interface Pending {
  readonly childId: string;
  readonly sessionId: string;
  readonly operation: ToggleOperation;
}

class ProfilePage {
  private binding: Binding | null = null;
  private request: AbortController | null = null;
  private pending: Pending | null = null;
  private confirmation: { readonly binding: Binding; readonly active: boolean } | null = null;
  private expiry: number | undefined;
  private message = "";
  private recovery: "reload" | "sign-in" | null = null;

  constructor() {
    controls.children.addEventListener("change", () => {
      const id = controls.children.value;
      if (isUuid(id)) this.select(id, true);
    });
    controls.toggle.addEventListener("click", () =>
      this.confirm(controls.toggle.dataset.active === "true"),
    );
    controls.stop.addEventListener("click", () => this.confirm(false));
    controls.cancel.addEventListener("click", () => this.closeConfirmation());
    controls.confirm.addEventListener("click", () => this.submitConfirmation());
    controls.dialog.addEventListener("close", () => {
      if (!controls.dialog.open) this.closeConfirmation();
    });
    controls.reload.addEventListener("click", () => void this.load());
    controls.retryToggle.addEventListener("click", () => {
      if (this.pending) void this.write(this.pending);
    });
    window.addEventListener("popstate", () => void this.load());
    window.addEventListener("offline", () => this.disconnect());
    window.addEventListener("online", () => this.readWhenIdle());
    window.addEventListener("focus", () => this.readWhenIdle());
    window.addEventListener("pagehide", () => this.suspend());
    window.addEventListener("pageshow", (event) => {
      if (event.persisted) this.readWhenIdle();
    });
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) this.suspend();
      else this.readWhenIdle();
    });
    watchOfflineInvalidation((childId) => {
      if (childId !== null && !sameId(childId, this.childId ?? "")) return;
      this.pending = null;
      void this.load();
    }, "recognition_adaptation");
    void this.load();
  }

  private readonly channel = this.watchSelection();

  private watchSelection(): BroadcastChannel | null {
    try {
      const channel = new BroadcastChannel("shenban.child-context");
      channel.addEventListener("message", (event: MessageEvent<unknown>) => {
        const selection = parseChildSelection(event.data);
        if (event.origin !== location.origin || !selection) return;
        const id = isUuid(selection.childId) ? selection.childId.toLowerCase() : null;
        this.select(id, false);
      });
      window.addEventListener("pagehide", (event) => {
        if (!event.persisted) channel.close();
      });
      return channel;
    } catch {
      return null;
    }
  }

  private get childId(): string | null {
    return profileChildId(location.search);
  }

  private select(childId: string | null, publish: boolean): void {
    if (childId === this.childId) return;
    this.pending = null;
    const path = childId ? recognitionProfilePath(childId) : "/recognition-profile";
    const url = new URL(path, location.origin);
    if (fromGuardianHome(location.search)) url.searchParams.set("source", "HME");
    history.replaceState(null, "", url);
    void this.load(publish);
    if (publish) this.channel?.postMessage({ type: "child-selection", childId });
  }

  private current(request: AbortController, childId: string): boolean {
    return (
      this.request === request &&
      !request.signal.aborted &&
      !document.hidden &&
      this.childId === childId
    );
  }

  private closeConfirmation(): void {
    this.confirmation = null;
    if (controls.dialog.open) controls.dialog.close();
    controls.dialogTitle.textContent = controls.dialogDescription.textContent = "";
  }

  private clear(preserveChoices = false): void {
    this.binding = null;
    this.request?.abort();
    this.request = null;
    window.clearTimeout(this.expiry);
    this.closeConfirmation();
    if (!preserveChoices) showChildren([], null);
  }

  private suspend(): void {
    this.clear();
    this.message = "正在核对当前儿童…";
    this.recovery = null;
    this.render();
  }

  private disconnect(): void {
    this.clear();
    this.message = "网络已断开，联网后可重新核对档案。";
    this.recovery = "reload";
    this.render();
  }

  private readWhenIdle(): void {
    if (!this.request && !this.confirmation && !document.hidden && navigator.onLine)
      void this.load();
  }

  private expectLiveSession(meta: SessionMetadata): void {
    window.clearTimeout(this.expiry);
    this.expiry = window.setTimeout(
      () => {
        this.clear();
        this.failure(new ProfileError("会话已到期，请重新登录。", 401));
        this.render();
      },
      Math.min(sessionLifetime(meta), 2_147_483_647),
    );
  }

  private failure(error: ProfileError): void {
    this.binding = null;
    this.message = error.message;
    this.recovery = error.status === 401 ? "sign-in" : "reload";
    if ([401, 403, 404, 410].includes(error.status)) {
      this.pending = null;
      showChildren([], null);
    } else if (this.pending) {
      this.message = "上次提交结果待核对。可以重试同一次操作。";
    }
  }

  private async load(preserveChoices = false, message = ""): Promise<void> {
    this.clear(preserveChoices);
    const childId = this.childId;
    if (this.pending?.childId !== childId) this.pending = null;
    this.message = "正在核对当前儿童…";
    this.recovery = null;
    if (!childId || document.hidden) {
      if (!childId) this.message = "请从孩子管理选择儿童后打开语音档案。";
      this.render();
      return;
    }
    if (!navigator.onLine) {
      this.disconnect();
      return;
    }
    const request = new AbortController();
    this.request = request;
    this.render();
    try {
      const { signal } = request;
      const session = await guardianSession(signal, childId);
      if (!this.current(request, childId)) return;
      const sessionId = session.meta.sessionId;
      if (this.pending && !sameId(this.pending.sessionId, sessionId)) this.pending = null;
      const choices = await childChoices(session.data.guardianChildIds, signal);
      if (!this.current(request, childId)) return;
      if (!choices.some((choice) => choice.childId === childId))
        throw new ProfileError("当前儿童档案已无法读取。", 404);
      showChildren(choices, childId);
      const profile = await readProfile(childId, signal);
      const latest = await guardianSession(signal, childId, sessionId);
      if (!this.current(request, childId)) return;
      const authorizedIds = new Set(latest.data.guardianChildIds.map((id) => id.toLowerCase()));
      showChildren(
        choices.filter((choice) => authorizedIds.has(choice.childId)),
        childId,
      );
      this.binding = { childId, sessionId, profile };
      this.expectLiveSession(latest.meta);
      this.message = message || (this.pending ? "上次提交结果待核对。" : "");
    } catch (error) {
      if (this.current(request, childId)) this.failure(problem(error));
    } finally {
      this.finish(request);
    }
  }

  private confirm(active: boolean): void {
    const binding = this.binding;
    const profile = binding?.profile;
    if (
      !binding ||
      !profile ||
      this.request ||
      this.pending ||
      this.confirmation ||
      !navigator.onLine ||
      this.childId !== binding.childId
    )
      return;
    if (active && !canEnable(profile)) return;
    const version = active ? profile.version : profile.activeVersion;
    if (version === null) return;
    this.confirmation = { binding, active };
    const verb = active ? "启用" : "停用";
    controls.dialogTitle.textContent = `确认${verb} v${version} 档案？`;
    controls.dialogDescription.textContent = active
      ? profile.activeVersion !== null
        ? `之后的识别将使用 v${version} 的个人适配，替代当前启用的 v${profile.activeVersion}。`
        : "之后的识别将使用这个版本的个人适配。"
      : "之后的识别将使用共用识别模型，已确认的样本会保留。";
    controls.confirm.textContent = `确认${verb}`;
    controls.dialog.showModal();
  }

  private submitConfirmation(): void {
    const confirmation = controls.dialog.open ? this.confirmation : null;
    this.closeConfirmation();
    if (!confirmation || this.binding !== confirmation.binding) return;
    const { childId, sessionId, profile } = confirmation.binding;
    if (profile)
      void this.write({
        childId,
        sessionId,
        operation: {
          key: crypto.randomUUID(),
          active: confirmation.active,
          expectedRevision: profile.revision,
        },
      });
  }

  private async write(pending: Pending): Promise<void> {
    const { childId, sessionId, operation } = pending;
    if (this.request || this.childId !== childId || document.hidden || !navigator.onLine) return;
    const request = new AbortController();
    this.request = request;
    this.message = "正在提交档案变更…";
    this.recovery = null;
    this.render();
    try {
      const { signal } = request;
      const { meta } = await guardianSession(signal, childId, sessionId);
      if (!this.current(request, childId)) return;
      this.pending = pending;
      await writeProfile(childId, operation, meta.csrfToken, signal);
      if (!this.current(request, childId)) return;
      this.pending = null;
      this.binding = null;
      this.message = "已收到启停回执，正在核对档案当前状态…";
      this.render();

      const profile = await readProfile(childId, signal);
      const latest = await guardianSession(signal, childId, sessionId);
      if (!this.current(request, childId)) return;
      this.binding = { childId, sessionId, profile };
      this.expectLiveSession(latest.meta);
      this.message = "";
    } catch (error) {
      if (!this.current(request, childId)) return;
      const failure = problem(error);
      if (this.pending === pending && [409, 422].includes(failure.status)) {
        this.pending = null;
        void this.load(false, failure.message);
      } else this.failure(failure);
    } finally {
      this.finish(request);
    }
  }

  private finish(request: AbortController): void {
    if (this.request !== request) return;
    this.request = null;
    this.render();
  }

  private render(): void {
    const childId = this.childId;
    const binding = this.binding?.childId === childId ? this.binding : null;
    const busy = !!this.request;
    const available = navigator.onLine && !busy;
    const query = childId ? "?" + new URLSearchParams({ childId }) : "";
    const fromHome = fromGuardianHome(location.search);
    controls.back.href = fromHome ? guardianHomePath(binding?.childId) : "/children" + query;
    controls.back.setAttribute("aria-label", fromHome ? "返回「我的」" : "返回孩子管理");
    controls.nav.hidden = !binding;
    controls.privacy.hidden = !binding || !available || this.pending !== null;
    if (!controls.privacy.hidden && binding)
      controls.privacy.href = privacyEntryPath(binding.childId, "H07", fromHome);
    else controls.privacy.removeAttribute("href");
    if (binding) {
      controls.manageChildren.href = "/children" + query;
      controls.records.href = "/expression-records" + query;
      controls.family.href = "/family" + query;
      controls.collect.href = parentCollectionPath(binding.childId);
      controls.adapt.href = parentCollectionPath(binding.childId, true);
    }
    showProfile(binding?.profile, !available || this.pending !== null);
    controls.feedback.hidden = !this.message && !this.recovery && !this.pending;
    if (controls.message.textContent !== this.message) controls.message.textContent = this.message;
    controls.reload.hidden = this.recovery !== "reload";
    controls.signIn.hidden = this.recovery !== "sign-in";
    controls.reload.disabled = !available;
    controls.retryToggle.hidden = !this.pending || busy;
    controls.retryToggle.disabled = !available;
  }
}

new ProfilePage();
