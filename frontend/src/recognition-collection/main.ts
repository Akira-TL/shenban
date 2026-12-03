import "@fontsource-variable/noto-sans-sc";
import "@phosphor-icons/web/duotone/style.css";
import "./styles.css";
import heroUrl from "../../../docs/design/child-collection/b01-hero.png?url";
import { watchOfflineInvalidation } from "../child-context/offline-access.ts";
import { parseChildSelection, selectionPath } from "../child-context/selection.ts";
import { fromCompanion, returnToCompanion } from "../companion/routes.ts";
import { sameId } from "../grants/api/primitives.ts";
import { isUuid } from "../member-invitations/primitives.ts";
import { recognitionProfilePath } from "../recognition-profile/routes.ts";
import { AdaptationPanel } from "./adaptation/job.ts";
import { clearAdaptationRecovery } from "./adaptation/recovery.ts";
import {
  checkSession,
  CollectionError,
  loadCollection,
  messageOf,
  statusOf,
  writeCollection,
} from "./api.ts";
import type { CollectionSnapshot } from "./api.ts";
import { readCapture } from "./capture/api.ts";
import { nextItem } from "./capture/flow.ts";
import { microphoneIssue, type MicrophoneIssue } from "./capture/microphone.ts";
import { CapturePanel } from "./capture/panel.ts";
import type { CollectionMutation, CollectionView } from "./contracts.ts";
import { profileState, readCollectionProfile } from "./profile.ts";
import { captureBackLabel, renderCollectionPage } from "./render-page.ts";
import type { ProfileState } from "./profile.ts";
import {
  adaptationSelection,
  captureSelection,
  collectionChild,
  collectionOrigin,
  fromRecognitionProfile,
  isCollectionProfileView,
  isSampleRetake,
  needsParentDraft,
  openAdaptation,
  openCollectionProfile,
  profileFromAdaptation,
  pushCapture,
  pushPlan,
  pushSampleReview,
  resolveParentReview,
  returnFromCollectionView,
  returnToCollectionSource,
  returnToPlan,
  returnToProfile,
  setCaptureItem,
  showingPlan,
} from "./routes.ts";
import { SampleReview, type SampleRecovery } from "./samples/panel.ts";
import {
  bindProfileDetails,
  closeDialog,
  confirmDiscard,
  controls,
  showMicrophoneIssue,
  showScreen,
} from "./view.ts";

interface Binding {
  readonly childId: string;
  readonly request: AbortController;
}

interface CaptureEntry {
  readonly push?: boolean;
  readonly retake?: boolean;
  readonly checkMicrophone?: boolean;
}

class CollectionPage {
  private binding: Binding | null = null;
  private sessionId: string | null = null;
  private snapshot: CollectionSnapshot | null = null;
  private profile: ProfileState | null = null;
  private capture: CapturePanel | null = null;
  private review: SampleReview | null = null;
  private job: AdaptationPanel | null = null;
  private reviewRecovery: SampleRecovery | null = null;
  private selectedPlanId: string | null = null;
  private pending: CollectionMutation | null = null;
  private plan = false;
  private busy = false;
  private leaving = false;
  private message = "";
  private retryRead = false;
  private timer: number | undefined;

  constructor() {
    controls.hero.src = heroUrl;
    bindProfileDetails(
      () => (this.snapshot ? Boolean(this.snapshot.directory.consentId) : null),
      () => this.openPlan(),
      () => this.leave(),
    );
    controls.back.addEventListener("click", () => this.back());
    controls.later.addEventListener("click", () => {
      if (captureSelection(location.search)?.samples) this.finishCapture(true);
      else if (isCollectionProfileView(location.search)) this.back();
      else this.leave();
    });
    controls.retry.addEventListener("click", () => {
      if (!this.busy && !this.pending) void this.load();
    });
    controls.primary.addEventListener("click", () => this.primaryAction());
    controls.selection.addEventListener("change", () => {
      this.selectedPlanId = controls.selection.value;
      this.render();
    });
    window.addEventListener("popstate", () => void this.load(true));
    window.addEventListener("pagehide", () => this.suspend());
    window.addEventListener("pageshow", (event) => {
      if (event.persisted && !document.hidden && !this.binding) void this.load();
    });
    window.addEventListener("focus", () => void this.verifySession());
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) this.suspend();
      else if (!this.binding) void this.load();
    });
    watchOfflineInvalidation((childId) => {
      if (childId !== null && !sameId(childId, collectionChild(location.search) ?? "")) return;
      this.reviewRecovery = null;
      clearAdaptationRecovery(childId ?? undefined);
      void this.load();
    }, "recognition_adaptation");
    this.watchSelection();
    void this.load();
  }

  private watchSelection(): void {
    try {
      const channel = new BroadcastChannel("shenban.child-context");
      channel.addEventListener("message", (event: MessageEvent<unknown>) => {
        const selection = parseChildSelection(event.data);
        if (event.origin !== location.origin || !selection) return;
        const id = isUuid(selection.childId) ? selection.childId.toLowerCase() : null;
        if (id === collectionChild(location.search)) return;
        const parent = fromRecognitionProfile(location.search);
        this.reviewRecovery = null;
        clearAdaptationRecovery();
        this.suspend();
        if (parent) location.replace(id ? recognitionProfilePath(id) : "/children");
        else location.replace(selectionPath(id));
      });
      window.addEventListener("pagehide", (event) => {
        if (!event.persisted) channel.close();
      });
    } catch {}
  }

  private current(binding: Binding): boolean {
    return (
      this.binding === binding &&
      !document.hidden &&
      !binding.request.signal.aborted &&
      collectionChild(location.search) === binding.childId
    );
  }

  private clear(): void {
    this.capture?.dispose();
    this.capture = null;
    this.review?.dispose();
    this.review = null;
    this.job?.dispose();
    this.job = null;
    this.binding?.request.abort();
    this.binding = null;
    this.sessionId = null;
    this.snapshot = null;
    this.profile = null;
    this.selectedPlanId = null;
    this.pending = null;
    this.busy = false;
    this.message = "";
    this.retryRead = false;
    window.clearTimeout(this.timer);
    closeDialog();
  }

  private suspend(): void {
    this.clear();
    this.render();
  }

  private result(snapshot: CollectionSnapshot): void {
    this.snapshot = snapshot;
    this.scheduleSessionCheck(snapshot.session);
  }

  private scheduleSessionCheck(session: CollectionSnapshot["session"]): void {
    this.sessionId = session.sessionId;
    window.clearTimeout(this.timer);
    const delay = Date.parse(session.sessionExpiresAt) - Date.parse(session.serverTime);
    this.timer = window.setTimeout(() => void this.load(), Math.min(delay, 2147483647));
  }

  private async verifySession(): Promise<void> {
    if (this.job) {
      await this.job.refresh();
      return;
    }
    if (this.review) {
      await this.review.verifyAccess();
      return;
    }
    if (this.capture) {
      await this.capture.verifyAccess();
      return;
    }
    const binding = this.binding;
    const sessionId = this.sessionId;
    if (!binding || !sessionId || !this.current(binding)) return;
    try {
      await checkSession(binding.childId, binding.request.signal, sessionId);
    } catch (error) {
      if (this.current(binding) && [401, 403, 404].includes(statusOf(error))) this.fail(error);
    }
  }

  private fail(error: unknown): void {
    const status = statusOf(error);
    if ([401, 403, 404, 409, 410].includes(status)) this.reviewRecovery = null;
    if ([401, 403, 404, 410].includes(status)) clearAdaptationRecovery();
    this.clear();
    this.message =
      [404, 410].includes(status) && adaptationSelection(location.search)
        ? "当前会话无法查看适配任务，请核对儿童和适配授权。"
        : status === 404 && captureSelection(location.search)?.samples
          ? "当前会话已无法查看这份草稿的样本，请核对采集授权。"
          : messageOf(error);
    this.retryRead = true;
    this.render();
  }

  private async loadProfile(binding: Binding): Promise<CollectionSnapshot | null> {
    const {
      childId,
      request: { signal },
    } = binding;
    const started = await checkSession(childId, signal);
    if (!this.current(binding)) return null;
    const [profile, collection] = await Promise.allSettled([
      readCollectionProfile(childId, signal),
      loadCollection(childId, signal),
    ]);
    if (!this.current(binding)) return null;
    if (profile.status === "rejected" && statusOf(profile.reason) === 401) throw profile.reason;
    if (collection.status === "rejected" && statusOf(collection.reason) === 401)
      throw collection.reason;
    const session = await checkSession(childId, signal, started.sessionId);
    if (!this.current(binding)) return null;
    if (
      collection.status === "fulfilled" &&
      !sameId(collection.value.session.sessionId, session.sessionId)
    )
      throw new CollectionError("会话已变化，请重新核对当前儿童。", 401);
    this.profile =
      profile.status === "fulfilled" ? profileState(profile.value) : { status: "unavailable" };
    this.retryRead = profile.status === "rejected" || collection.status === "rejected";
    if (collection.status === "fulfilled") return { ...collection.value, session };
    this.scheduleSessionCheck(session);
    this.message = messageOf(collection.reason);
    return null;
  }

  private async load(focus = false, message = "", retake = false): Promise<void> {
    this.clear();
    this.leaving = false;
    const childId = collectionChild(location.search);
    const target = captureSelection(location.search);
    const adaptation = adaptationSelection(location.search);
    const parent = fromRecognitionProfile(location.search);
    const profileView = isCollectionProfileView(location.search);
    this.plan =
      showingPlan(childId) ||
      Boolean(childId && (target || adaptation || (parent && !profileView)));
    if (!childId || document.hidden) {
      if (!childId)
        this.message = parent
          ? "请从语音档案选择儿童后开始采集。"
          : "请从已核对儿童的对话页打开语音档案。";
      this.render(focus);
      return;
    }
    if (adaptation && !adaptation.jobId) {
      this.message = "适配任务链接无效，请返回采集计划。";
      this.render(focus);
      return;
    }
    const binding: Binding = { childId, request: new AbortController() };
    this.binding = binding;
    this.message = "正在核对当前儿童的语音档案…";
    this.render(focus);
    try {
      if (adaptation?.jobId) {
        await this.enterAdaptation(binding, adaptation.collectionId, adaptation.jobId);
        return;
      }
      const snapshot = this.plan
        ? await loadCollection(childId, binding.request.signal)
        : await this.loadProfile(binding);
      if (!this.current(binding)) return;
      if (!snapshot) {
        this.render();
        return;
      }
      const recovery = this.reviewRecovery;
      if (
        recovery &&
        (!snapshot.draft ||
          !sameId(recovery.collectionId, snapshot.draft.collectionId) ||
          !sameId(recovery.sessionId, snapshot.session.sessionId))
      )
        this.reviewRecovery = null;
      this.result(snapshot);
      this.selectedPlanId =
        this.draftPlan?.collectionPlanVersionId ??
        snapshot.directory.plans[0]?.collectionPlanVersionId ??
        null;
      if (needsParentDraft(location.search)) {
        resolveParentReview(snapshot.draft?.collectionId ?? null);
        if (snapshot.draft) {
          await this.enterReview(snapshot.draft, binding, snapshot);
          return;
        }
        this.message = snapshot.directory.consentId
          ? "暂无可用于适配的采集草稿，请先采集并确认样本。"
          : "当前儿童没有有效的识别采集授权。";
        this.render(focus);
        return;
      }
      if (target) {
        const { draft } = snapshot;
        if (draft && sameId(draft.collectionId, target.collectionId)) {
          if (target.samples) await this.enterReview(draft, binding, snapshot);
          else await this.enterCapture(draft, target.itemId, { retake });
          return;
        }
        this.message = snapshot.directory.consentId
          ? "这份采集草稿当前不可用，请返回采集计划。"
          : "当前儿童没有有效的识别采集授权。";
      } else {
        this.message = message;
      }
      this.render();
    } catch (error) {
      if (this.current(binding)) this.fail(error);
    }
  }

  private get draftPlan() {
    const snapshot = this.snapshot;
    const draft = snapshot?.draft;
    return draft && snapshot
      ? (snapshot.directory.plans.find((item) =>
          sameId(item.collectionPlanVersionId, draft.collectionPlanVersionId),
        ) ?? null)
      : null;
  }

  private get selectedPlan() {
    return (
      this.snapshot?.directory.plans.find(
        (item) => item.collectionPlanVersionId === this.selectedPlanId,
      ) ?? null
    );
  }

  private openPlan(): void {
    const binding = this.binding;
    if (this.plan || this.pending || !this.snapshot || !binding || !this.current(binding)) return;
    pushPlan(binding.childId);
    void this.load(true);
  }

  private back(): void {
    const childId = collectionChild(location.search);
    const parent = fromRecognitionProfile(location.search);
    if (adaptationSelection(location.search) || captureSelection(location.search)) {
      if (parent && childId && !collectionOrigin(childId)) this.leave();
      else this.finishCapture();
      return;
    }
    const profileView = isCollectionProfileView(location.search);
    const returnToJob = !this.plan && profileFromAdaptation(childId);
    if ((!this.plan && !returnToJob) || (parent && !profileView)) {
      this.leave();
      return;
    }
    if (this.leaving) return;
    this.leaving = true;
    this.suspend();
    if (returnToJob) history.back();
    else if (!returnToProfile()) void this.load(true);
  }

  private finishCapture(plan = false): void {
    if (this.leaving) return;
    const childId = collectionChild(location.search);
    if (!childId) {
      this.leave();
      return;
    }
    this.leaving = true;
    this.suspend();
    const returned = plan ? returnToPlan(childId) : returnFromCollectionView(childId);
    if (!returned) void this.load(true);
  }

  private leave(): void {
    if (this.leaving) return;
    const childId = collectionChild(location.search);
    this.leaving = true;
    this.suspend();
    if (childId && fromCompanion(location.search)) returnToCompanion(childId);
    else returnToCollectionSource(childId, this.plan);
  }

  private requestDiscard(draft: CollectionView): void {
    if (this.pending || this.busy || this.snapshot?.draft !== draft) return;
    confirmDiscard(draft, this.draftPlan, () => {
      void this.mutate({ action: "discard", draft, key: crypto.randomUUID() });
    });
  }

  private resumeDraft(draft: CollectionView): void {
    const plan = this.draftPlan;
    if (!plan || this.snapshot?.draft !== draft) return;
    if (draft.confirmedItemIds.length >= plan.items.length) this.openSamples(draft);
    else
      void this.enterCapture(draft, null, {
        push: !captureSelection(location.search),
        checkMicrophone: this.plan,
      });
  }

  private primaryAction(): void {
    if (this.busy || this.leaving) return;
    if (this.review) {
      this.review.primaryAction();
      return;
    }
    if (this.pending) {
      void this.mutate(this.pending);
      return;
    }
    if (!this.plan) {
      this.openPlan();
      return;
    }
    if (!this.snapshot) return;
    const { draft, directory } = this.snapshot;
    if (draft) {
      if (this.selectedPlan !== this.draftPlan) {
        this.selectedPlanId = this.draftPlan?.collectionPlanVersionId ?? null;
        this.render();
      } else {
        this.resumeDraft(draft);
      }
      return;
    }
    const plan = this.selectedPlan;
    if (directory.consentId && plan) {
      void this.mutate({
        action: "create",
        key: crypto.randomUUID(),
        planId: plan.collectionPlanVersionId,
        consentId: directory.consentId,
      });
    }
  }

  private async enterCapture(
    draft: CollectionView,
    itemId: string | null,
    { push = false, retake = false, checkMicrophone = false }: CaptureEntry = {},
  ): Promise<void> {
    const binding = this.binding;
    const snapshot = this.snapshot;
    if (!binding || !snapshot || this.busy || !this.current(binding)) return;
    const signal = binding.request.signal;
    closeDialog();
    this.busy = true;
    this.message = "正在核对采集计划与录音条件…";
    this.retryRead = false;
    this.render();
    let issue: MicrophoneIssue | null = null;
    try {
      const context = await readCapture(draft, signal);
      const session = await checkSession(binding.childId, signal, snapshot.session.sessionId);
      if (!this.current(binding)) return;
      this.result({ ...snapshot, session, draft: context.collection });
      this.selectedPlanId = context.plan.collectionPlanVersionId;
      if (!context.recordingAvailable) {
        this.message = context.unavailableReason ?? "当前录音条件不可用，可以稍后继续采集。";
        return;
      }
      if (
        !retake &&
        itemId &&
        context.collection.confirmedItemIds.some((id) => sameId(id, itemId)) &&
        !context.samples.some((sample) => sample.confirmed && sameId(sample.itemId, itemId))
      ) {
        this.message = "这题的确认录音当前无法读取。";
        return;
      }
      const item = itemId
        ? context.plan.items.find((entry) => sameId(entry.itemId, itemId))
        : nextItem(context);
      if (!item) {
        if (!itemId && context.plan.items.length && collectionOrigin(binding.childId) === "samples")
          this.finishCapture();
        else
          this.message = itemId
            ? "这道题当前不在采集计划中。"
            : context.plan.items.length
              ? "这份计划的题目已全部确认，可以返回计划查看样本。"
              : "这份计划暂无题目。";
        return;
      }
      const recoverable =
        !retake && context.samples.some((sample) => sameId(sample.itemId, item.itemId));
      if (checkMicrophone && !recoverable) {
        this.message = "正在核对麦克风权限…";
        this.render();
        issue = await microphoneIssue(signal);
        if (!this.current(binding)) return;
        if (issue) {
          this.message = "";
          return;
        }
      }
      this.message = "";
      const collectionId = context.collection.collectionId;
      if (push) pushCapture(binding.childId, collectionId, item.itemId);
      const origin = collectionOrigin(binding.childId);
      const fromSamples = origin === "samples";
      const backLabel = captureBackLabel(origin);
      this.plan = true;
      this.capture = new CapturePanel(controls.capture, context, session.sessionId, {
        screen: (quality) => {
          showScreen(quality ? "quality" : "capture", true);
          controls.back.setAttribute("aria-label", backLabel);
        },
        leave: () => this.finishCapture(),
        finished: (fresh) => this.openSamples(fresh.collection, fromSamples),
        returnAfterItem: isSampleRetake(binding.childId),
        parentSupplement: fromRecognitionProfile(location.search),
        backLabel,
        invalid: (error) => this.fail(error),
        itemChanged: setCaptureItem,
        selected: () => {
          const target = captureSelection(location.search);
          return this.binding === binding &&
            collectionChild(location.search) === binding.childId &&
            target &&
            !target.samples &&
            sameId(target.collectionId, collectionId)
            ? context.collection.childId
            : null;
        },
      });
      this.capture.open(item, retake);
    } catch (error) {
      if (!this.current(binding)) return;
      if ([401, 403, 404].includes(statusOf(error))) this.fail(error);
      else {
        this.message = messageOf(error);
        this.retryRead = true;
      }
    } finally {
      if (this.current(binding)) {
        this.busy = false;
        this.render();
        if (issue) {
          controls.primary.focus({ preventScroll: true });
          showMicrophoneIssue(issue, () => this.leave());
        }
      }
    }
  }

  private openSamples(draft: CollectionView, fromSamples = false): void {
    const binding = this.binding;
    if (!binding || !this.current(binding) || this.busy || this.leaving) return;
    if (fromSamples) {
      this.finishCapture();
      return;
    }
    pushSampleReview(binding.childId, draft.collectionId);
    void this.load(true);
  }

  private openJob(binding: Binding, collectionId: string, jobId: string, replace = false): void {
    if (!this.current(binding) || this.leaving) return;
    openAdaptation(binding.childId, collectionId, jobId, replace);
    void this.load(true);
  }

  private async enterAdaptation(
    binding: Binding,
    collectionId: string | null,
    jobId: string,
  ): Promise<void> {
    const search = location.search;
    const current = () => this.current(binding) && location.search === search;
    const session = await checkSession(binding.childId, binding.request.signal);
    if (!current()) return;
    this.scheduleSessionCheck(session);
    this.message = "";
    this.job = new AdaptationPanel(
      controls.job,
      { childId: binding.childId, collectionId, jobId },
      session.sessionId,
      {
        current,
        invalid: (error) => this.fail(error),
        leave: () => this.leave(),
        leaveLabel: fromRecognitionProfile(search) ? "返回语音档案" : "返回表达首页",
        viewProfile: () => {
          if (!current() || this.leaving) return;
          openCollectionProfile(binding.childId);
          void this.load(true);
        },
        open: (job) => this.openJob(binding, job.collectionId, job.jobId, true),
      },
    );
    this.render();
    void this.job.refresh();
  }

  private async enterReview(
    draft: CollectionView,
    binding: Binding,
    snapshot: CollectionSnapshot,
  ): Promise<void> {
    this.message = "正在读取这份草稿的样本…";
    this.render();
    const signal = binding.request.signal;
    const context = await readCapture(draft, signal);
    const session = await checkSession(binding.childId, signal, snapshot.session.sessionId);
    if (!this.current(binding)) return;
    this.result({ ...snapshot, session, draft: context.collection });
    this.message = "";
    this.review = new SampleReview(
      context,
      session.sessionId,
      {
        current: () => {
          const current = captureSelection(location.search);
          return (
            this.current(binding) &&
            Boolean(
              current?.samples && sameId(current.collectionId, context.collection.collectionId),
            )
          );
        },
        updated: (data, updated) =>
          this.result({ ...snapshot, session: updated, draft: data.collection }),
        changed: () => this.render(),
        invalid: (error) => this.fail(error),
        resume: (itemId, retake) => {
          pushCapture(binding.childId, context.collection.collectionId, itemId, retake);
          void this.load(true, "", retake);
        },
        recover: (pending) => {
          this.reviewRecovery = pending;
        },
        openAdaptation: (jobId) => this.openJob(binding, context.collection.collectionId, jobId),
      },
      this.reviewRecovery,
    );
    this.render();
  }

  private async mutate(operation: CollectionMutation): Promise<void> {
    const binding = this.binding;
    const snapshot = this.snapshot;
    if (!binding || !snapshot || !this.current(binding) || this.busy) return;
    const retry = this.pending === operation;
    this.busy = true;
    this.message = operation.action === "create" ? "正在建立采集草稿…" : "正在清除采集草稿…";
    this.render();
    const signal = binding.request.signal;
    const sessionId = snapshot.session.sessionId;
    let received = false;
    let created: CollectionView | null = null;
    try {
      const session = await checkSession(binding.childId, signal, sessionId);
      if (!this.current(binding)) return;
      const result = await writeCollection(binding.childId, operation, session.csrfToken, signal);
      received = true;
      const confirmed = await checkSession(binding.childId, signal, sessionId);
      if (!this.current(binding)) return;
      this.pending = null;
      if (operation.action === "create" && result.status === "discarded") {
        void this.load(false, "原操作对应的草稿已被清除，请核对当前采集状态。");
        return;
      }
      this.result({
        ...snapshot,
        session: confirmed,
        draft: result.status === "draft" ? result : null,
      });
      if (operation.action === "create" && result.status === "draft") created = result;
      this.message = operation.action === "create" ? "采集草稿已建立。" : "采集草稿已清除。";
    } catch (error) {
      if (!this.current(binding)) return;
      const status = statusOf(error);
      if (status === 401 || status === 403) this.fail(error);
      else if ([404, 409, 410, 422].includes(status)) void this.load(false, messageOf(error));
      else {
        const uncertain =
          retry || received || (error instanceof CollectionError && error.outcomeUnknown);
        this.pending = uncertain ? operation : null;
        this.message = uncertain
          ? "本次操作结果暂无法核对。可以重试同一次操作。"
          : messageOf(error);
      }
    } finally {
      if (this.current(binding)) {
        this.busy = false;
        this.render();
      }
    }
    if (created && this.current(binding)) this.resumeDraft(created);
  }

  private render(focus = false): void {
    if (this.capture) return;
    renderCollectionPage(
      {
        snapshot: this.snapshot,
        profile: this.profile,
        plan: this.plan,
        selectedPlan: this.selectedPlan,
        draftPlan: this.draftPlan,
        pending: this.pending?.action ?? null,
        review: this.review,
        busy: this.busy,
        message: this.message,
        retryRead: this.retryRead,
      },
      {
        resume: (draft) => this.resumeDraft(draft),
        discard: (draft) => this.requestDiscard(draft),
        leave: () => this.leave(),
        samples: (draft) => this.openSamples(draft),
        openItem: (draft, itemId) => {
          void this.enterCapture(draft, itemId, { push: !captureSelection(location.search) });
        },
        start: () => this.primaryAction(),
      },
      focus,
    );
  }
}

new CollectionPage();
