import { fromCompanion } from "../companion/routes.ts";
import type { CollectionSnapshot } from "./api.ts";
import type { CollectionMutation, CollectionPlanVersion, CollectionView } from "./contracts.ts";
import type { ProfileState } from "./profile.ts";
import {
  adaptationSelection,
  captureSelection,
  collectionChild,
  collectionOrigin,
  fromRecognitionProfile,
  isCollectionProfileView,
  profileFromAdaptation,
} from "./routes.ts";
import type { SampleReview } from "./samples/panel.ts";
import {
  controls,
  showDraft,
  showDraftCard,
  showFeedback,
  showPlans,
  showProfileStatus,
  showScreen,
} from "./view.ts";

interface PageState {
  readonly snapshot: CollectionSnapshot | null;
  readonly profile: ProfileState | null;
  readonly plan: boolean;
  readonly selectedPlan: CollectionPlanVersion | null;
  readonly draftPlan: CollectionPlanVersion | null;
  readonly pending: CollectionMutation["action"] | null;
  readonly review: Pick<SampleReview, "primaryLabel" | "working"> | null;
  readonly busy: boolean;
  readonly message: string;
  readonly retryRead: boolean;
}

interface Actions {
  readonly resume: (draft: CollectionView) => void;
  readonly discard: (draft: CollectionView) => void;
  readonly leave: () => void;
  readonly samples: (draft: CollectionView) => void;
  readonly openItem: (draft: CollectionView, itemId: string) => void;
  readonly start: () => void;
}

export function captureBackLabel(origin: ReturnType<typeof collectionOrigin>): string {
  if (origin === "profile") return "返回语音档案";
  return origin === "samples" ? "返回样本确认" : "返回采集计划";
}

function primaryLabel(state: PageState): string {
  if (state.pending) return state.pending === "create" ? "重试建立草稿" : "重试清除草稿";
  if (!state.snapshot) return "";
  if (!state.plan) return "查看采集计划";
  const { draft } = state.snapshot;
  if (draft) {
    const plan = state.draftPlan;
    if (!plan || !plan.items.length) return "";
    if (plan !== state.selectedPlan) return "回到草稿的计划";
    if (draft.confirmedItemIds.length >= plan.items.length) return "";
    return draft.confirmedItemIds.length ? "继续采集" : "开始采集";
  }
  return state.snapshot.directory.consentId && state.selectedPlan ? "开始采集" : "";
}

function availability(state: PageState): string {
  const snapshot = state.snapshot;
  if (!snapshot) return "";
  const missing = !snapshot.directory.plans.length;
  if (!snapshot.directory.consentId) {
    return missing
      ? "当前儿童没有有效的识别采集授权，也暂无适用的已审核计划。"
      : "当前儿童没有有效的识别采集授权。可以查看计划，请由监护人核对授权后再建立草稿。";
  }
  if (snapshot.draft && !state.draftPlan) return "这份草稿关联的计划版本当前不可用。";
  if (missing) return "暂无适用于当前儿童的已审核采集计划。";
  if (state.plan && snapshot.draft && state.selectedPlan !== state.draftPlan)
    return "已有一份采集草稿。打开草稿可查看它所用的计划。";
  return "";
}

export function renderCollectionPage(state: PageState, actions: Actions, focus: boolean): void {
  const target = captureSelection(location.search);
  const childId = collectionChild(location.search);
  showProfileStatus(state.plan ? null : state.profile);
  controls.later.textContent = "稍后再说";
  controls.retry.disabled = state.busy || state.pending !== null;
  if (adaptationSelection(location.search)) {
    showScreen("adaptation", focus);
    if (childId && collectionOrigin(childId) === "samples")
      controls.back.setAttribute("aria-label", "返回样本确认");
    else if (fromRecognitionProfile(location.search))
      controls.back.setAttribute("aria-label", "返回语音档案");
    showFeedback(state.message, state.retryRead);
    return;
  }
  if (target?.samples && childId) {
    showScreen("samples", focus);
    const origin = collectionOrigin(childId);
    if (origin === "capture") controls.back.setAttribute("aria-label", "返回录音质量检查");
    else if (origin === "profile" || (fromRecognitionProfile(location.search) && !origin))
      controls.back.setAttribute("aria-label", "返回语音档案");
    showFeedback(state.message, state.retryRead);
    const label = state.review?.primaryLabel ?? "";
    controls.primary.textContent = label;
    controls.primary.hidden = !label;
    controls.primary.disabled = state.review?.working ?? false;
    controls.later.disabled = controls.primary.disabled;
    return;
  }
  showScreen(state.plan ? "plan" : "profile", focus);
  if (!state.plan && fromCompanion(location.search))
    controls.back.setAttribute("aria-label", "返回伙伴");
  if (isCollectionProfileView(location.search)) {
    if (state.plan) controls.later.textContent = "返回语音档案";
    else if (profileFromAdaptation(childId)) {
      controls.back.setAttribute("aria-label", "返回适配结果");
      controls.later.textContent = "返回适配结果";
    } else if (fromRecognitionProfile(location.search)) {
      controls.back.setAttribute("aria-label", "返回家长语音档案");
      controls.later.textContent = "返回家长语音档案";
    }
  }
  if (state.plan && target) {
    controls.back.setAttribute(
      "aria-label",
      captureBackLabel(childId ? collectionOrigin(childId) : null),
    );
  }
  controls.later.disabled = false;
  const draft = state.snapshot?.draft ?? null;
  const locked = state.busy || state.pending !== null;
  const selected = state.plan ? state.selectedPlan : null;
  const canStart =
    !locked &&
    selected &&
    state.snapshot?.directory.consentId &&
    (!draft ||
      (selected === state.draftPlan && draft.confirmedItemIds.length < selected.items.length));
  showDraftCard(
    state.plan ? null : draft,
    state.draftPlan,
    locked,
    () => {
      if (draft) actions.resume(draft);
    },
    () => {
      if (draft) actions.discard(draft);
    },
    () => actions.leave(),
  );
  showPlans(
    state.plan ? (state.snapshot?.directory.plans ?? null) : null,
    selected,
    draft,
    locked,
    {
      view: () => {
        if (draft) showDraft(draft, state.draftPlan);
      },
      discard: () => {
        if (draft) actions.discard(draft);
      },
      openItem: (itemId) => {
        if (draft) actions.openItem(draft, itemId);
      },
      samples: () => {
        if (draft) actions.samples(draft);
      },
      start: canStart ? () => actions.start() : null,
    },
  );
  showFeedback(state.message || availability(state), state.retryRead);
  const label = primaryLabel(state);
  controls.primary.textContent = label;
  controls.primary.hidden = !label;
  controls.primary.disabled = state.busy;
}
