import { action, el, icon } from "../reading/ui/dom.ts";
import { sameId } from "../grants/api/primitives.ts";
import { microphoneSettings, type MicrophoneIssue } from "./capture/microphone.ts";
import {
  categories,
  type Category,
  type CollectionPlanVersion,
  type CollectionView,
} from "./contracts.ts";
import type { ProfileState } from "./profile.ts";

const descriptions = new Map([
  ["recognition", "经确认的语音样本可以帮助声伴适配你的发音方式。"],
  ["practice", "先听示范，再自然地跟读，录音提交后会检查质量。"],
  ["progress", "采集可以分几次完成，已经确认的题目会保存在草稿里。"],
]);

export const categoryLabels: Readonly<Record<Category, { label: string; glyph: string }>> = {
  syllable: { label: "单音节", glyph: "music-note" },
  word: { label: "常用词语", glyph: "cards" },
  sentence: { label: "短句表达", glyph: "chat-dots" },
};

function control<T extends HTMLElement>(id: string): T {
  const element = document.getElementById(id);
  if (!element) throw new Error(`语音档案缺少控件 ${id}`);
  return element as T;
}

const page = control("collection-page");
const heading = control("collection-heading");
const profile = control("collection-profile");
const planPage = control("collection-plan");
const draftCard = control("collection-draft");
const profileStatus = control("collection-profile-status");
const profileStatusTitle = control("collection-profile-status-title");
const profileVersion = control("collection-profile-version");
const capturePage = control("collection-capture");
const footer = control("collection-footer");
const state = control("collection-state");
const catalog = control("collection-catalog");
const picker = control("collection-picker");
const feedback = control("collection-feedback");
const dialog = control<HTMLDialogElement>("collection-dialog");
const dialogTitle = control("collection-dialog-title");
const dialogContent = control("collection-dialog-content");
const dialogActions = control("collection-dialog-actions");

export const controls = {
  back: control<HTMLButtonElement>("collection-back"),
  hero: control<HTMLImageElement>("collection-hero"),
  later: control<HTMLButtonElement>("collection-later"),
  primary: control<HTMLButtonElement>("collection-primary"),
  retry: control<HTMLButtonElement>("collection-retry"),
  selection: control<HTMLSelectElement>("collection-selection"),
  capture: capturePage,
  samples: control("collection-samples"),
  job: control("collection-job"),
  dialog,
  heading,
};

const screens = {
  profile: { page: "B01", title: "语音档案", back: "返回对话" },
  plan: { page: "B02", title: "语音采集计划", back: "返回语音档案" },
  capture: { page: "B03", title: "跟读采集", back: "返回采集计划" },
  quality: { page: "B04", title: "录音质量检查", back: "返回采集计划" },
  samples: { page: "B05", title: "样本确认", back: "返回采集计划" },
  adaptation: { page: "B06", title: "语音档案适配", back: "返回采集计划" },
};

export function showScreen(screen: keyof typeof screens, focus: boolean): void {
  const capture = screen === "capture" || screen === "quality";
  page.classList.toggle("plan-screen", screen === "plan");
  page.classList.toggle("capture-screen", screen === "capture");
  page.classList.toggle("quality-screen", screen === "quality");
  page.classList.toggle("samples-screen", screen === "samples");
  page.classList.toggle("adaptation-screen", screen === "adaptation");
  page.dataset.page = screens[screen].page;
  profile.hidden = screen !== "profile";
  planPage.hidden = screen !== "plan";
  capturePage.hidden = !capture;
  controls.samples.hidden = screen !== "samples";
  controls.job.hidden = screen !== "adaptation";
  footer.hidden = capture || screen === "adaptation";
  if (capture) state.hidden = true;
  heading.textContent = screens[screen].title;
  document.title = `${heading.textContent} · 声伴`;
  controls.back.setAttribute("aria-label", screens[screen].back);
  if (focus) {
    heading.focus({ preventScroll: true });
    window.scrollTo(0, 0);
  }
}

export function showFeedback(message: string, retry: boolean): void {
  if (feedback.textContent !== message) feedback.textContent = message;
  feedback.hidden = !message;
  controls.retry.hidden = !retry;
  state.hidden = !message && !retry;
}

const profileLabels = {
  active: "专属识别档案使用中",
  disabled: "专属识别档案已停用",
  candidate: "已有候选档案",
  missing: "还没有专属识别档案",
  unavailable: "暂时无法查看识别档案",
} as const;

export function showProfileStatus(state: ProfileState | null): void {
  const title = state ? profileLabels[state.status] : "";
  const version = state && "version" in state ? `第 ${state.version} 版` : "";
  if (profileStatusTitle.textContent !== title) profileStatusTitle.textContent = title;
  if (profileVersion.textContent !== version) profileVersion.textContent = version;
  profileVersion.hidden = !version;
  profileStatus.hidden = state === null;
}

export function showDialog(title: string, content: Node[], buttons: HTMLButtonElement[]): void {
  dialogTitle.textContent = title;
  dialogContent.replaceChildren(...content);
  dialogActions.replaceChildren(...buttons);
  if (!dialog.open) dialog.showModal();
  dialogTitle.focus();
}

function emptyDialog(): void {
  dialogTitle.textContent = "";
  dialogContent.replaceChildren();
  dialogActions.replaceChildren();
}

export function closeDialog(): void {
  if (dialog.open) dialog.close();
  emptyDialog();
}

dialog.addEventListener("close", () => {
  if (!dialog.open) emptyDialog();
});

export function bindProfileDetails(
  consent: () => boolean | null,
  openPlan: () => void,
  later: () => void,
): void {
  for (const button of profile.querySelectorAll<HTMLButtonElement>("[data-benefit]")) {
    button.addEventListener("click", () => {
      const benefit = descriptions.get(button.dataset.benefit ?? "");
      if (!benefit) return;
      const allowed = consent();
      const next = action(
        "开始建档",
        () => {
          closeDialog();
          openPlan();
        },
        "primary",
      );
      next.disabled = allowed === null;
      const status =
        allowed === null
          ? "暂未核对识别适配授权。"
          : allowed
            ? "识别适配授权有效。"
            : "开始采集前需要监护人同意识别适配。";
      showDialog(
        "专属识别档案",
        [
          el("p", benefit),
          el("p", "录音会经过质量检查。你可以分次采集，随时休息。"),
          el("p", status),
        ],
        [
          action(
            "稍后",
            () => {
              closeDialog();
              later();
            },
            "secondary",
          ),
          next,
        ],
      );
    });
  }
}

function closeButton(label = "关闭"): HTMLButtonElement {
  return action(label, closeDialog, "secondary");
}

function draftProgress(draft: CollectionView, plan: CollectionPlanVersion | null): string {
  const count = draft.confirmedItemIds.length;
  return plan ? `已确认 ${count} / ${plan.items.length} 题` : `已确认 ${count} 题`;
}

function draftDetails(draft: CollectionView, plan: CollectionPlanVersion | null): HTMLElement[] {
  const progress = el("p", draftProgress(draft, plan));
  if (!plan) return [progress, el("p", "这份草稿关联的计划版本当前不可用。")];
  const confirmed = new Set(draft.confirmedItemIds.map((id) => id.toLowerCase()));
  const next = plan.items.find((item) => !confirmed.has(item.itemId.toLowerCase()));
  return [
    el("p", `${plan.title} · 第 ${plan.version} 版`),
    progress,
    el("p", next ? `下一项 · ${categoryLabels[next.category].label}` : "计划题目已全部确认。"),
  ];
}

export function showDraftCard(
  draft: CollectionView | null,
  plan: CollectionPlanVersion | null,
  locked: boolean,
  open: () => void,
  discard: () => void,
  later: () => void,
): void {
  draftCard.replaceChildren();
  if (!draft) return;
  const card = el("div", undefined, "surface draft-card");
  const completed = Boolean(plan && draft.confirmedItemIds.length === plan.items.length);
  card.append(el("h3", completed ? "发现已完成采集的草稿" : "发现未完成草稿"));
  card.append(...draftDetails(draft, plan));
  const buttons = el("div", undefined, "dialog-actions");
  const openDraft = action(completed ? "查看已确认样本" : "继续采集", open, "primary");
  const keepDraft = action("保留草稿，稍后", later, "secondary");
  const clearDraft = action("清除草稿", discard, "danger");
  openDraft.disabled = locked || !plan;
  clearDraft.disabled = locked;
  clearDraft.setAttribute("aria-haspopup", "dialog");
  buttons.append(openDraft, keepDraft, clearDraft);
  card.append(buttons);
  draftCard.append(card);
}

export function confirmDiscard(
  draft: CollectionView,
  plan: CollectionPlanVersion | null,
  discard: () => void,
): void {
  const confirm = action(
    "确认清除",
    () => {
      closeDialog();
      discard();
    },
    "danger",
  );
  showDialog(
    "清除这份采集草稿？",
    [el("p", draftProgress(draft, plan)), el("p", "清除后，这份草稿将无法继续使用。")],
    [closeButton("保留草稿"), confirm],
  );
}

export function confirmRetake(hasConfirmed: boolean, retake: () => void): void {
  showDialog(
    hasConfirmed ? "替换当前录音？" : "重录本题？",
    [
      el(
        "p",
        hasConfirmed
          ? "只重录这一题。确认新录音前，可以继续试听已确认的录音。"
          : "录完可以提交检查，再决定是否确认这段录音。",
      ),
    ],
    [
      closeButton(hasConfirmed ? "保留原录音" : "返回检查结果"),
      action(
        "开始重录",
        () => {
          closeDialog();
          retake();
        },
        "primary",
      ),
    ],
  );
}

export function showDraft(draft: CollectionView, plan: CollectionPlanVersion | null): void {
  showDialog("采集草稿", draftDetails(draft, plan), [closeButton()]);
}

function showCategory(
  plan: CollectionPlanVersion,
  category: Category,
  draft: CollectionView | null,
  openItem: (itemId: string) => void,
  start: (() => void) | null,
): void {
  const label = categoryLabels[category].label;
  const items = plan.items.filter((item) => item.category === category);
  const confirmed = new Set(draft?.confirmedItemIds.map((id) => id.toLowerCase()));
  const list = el("ol", undefined, "item-list");
  for (const item of items) {
    const row = el("li", item.text);
    if (confirmed.has(item.itemId.toLowerCase())) {
      const open = action("查看录音", () => openItem(item.itemId), "secondary");
      open.setAttribute("aria-label", `查看「${item.text}」的录音`);
      row.append(el("small", "已确认"), open);
    }
    list.append(row);
  }
  const done = items.filter((item) => confirmed.has(item.itemId.toLowerCase())).length;
  const content = [el("p", `${label} · ${items.length} 题 · 已确认 ${done} 题`)];
  if (items.length) content.push(el("p", "可以随时暂停，已确认的样本会保存。"));
  const buttons = [closeButton("返回计划")];
  if (start && items.length)
    buttons.push(
      action(
        draft ? "继续采集" : "从第一题开始",
        () => {
          closeDialog();
          start();
        },
        "primary",
      ),
    );
  showDialog("采集任务详情", items.length ? [...content, list] : content, buttons);
}

export function showMicrophoneIssue(issue: MicrophoneIssue, later: () => void): void {
  const back = closeButton("返回计划");
  const postpone = action(
    "稍后采集",
    () => {
      closeDialog();
      later();
    },
    "secondary",
  );
  if (issue === "denied") {
    const guide = action(
      "查看设置指引",
      () => {
        showDialog("麦克风设置指引", [el("p", microphoneSettings)], [postpone, back]);
      },
      "primary",
    );
    showDialog("未开启麦克风", [el("p", "允许使用麦克风后可以继续采集。")], [postpone, guide]);
    return;
  }
  const message =
    issue === "missing"
      ? "当前设备没有可用的麦克风，请连接后再继续。"
      : "当前无法打开麦克风，请检查设备与浏览器的录音设置。";
  showDialog("麦克风暂不可用", [el("p", message)], [postpone, back]);
}

function language(locale: string): string {
  try {
    return new Intl.DisplayNames(["zh-CN"], { type: "language" }).of(locale) ?? locale;
  } catch {
    return locale;
  }
}

function ageRange(plan: CollectionPlanVersion): string {
  const { minYears, maxYears } = plan.ageRange;
  return minYears === maxYears ? `${minYears} 岁` : `${minYears}–${maxYears} 岁`;
}

function showPlanDetails(plan: CollectionPlanVersion): void {
  const date = new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai" });
  showDialog(
    "适用条件",
    [
      el("p", `${plan.title} · 第 ${plan.version} 版`),
      el("p", `${ageRange(plan)} · ${language(plan.locale)}`),
      el("p", plan.deviceNotes),
      el("p", plan.dataOrigin === "synthetic" ? "合成资料测试计划" : "真实资料采集计划"),
      el("p", `发布日期为 ${date.format(new Date(plan.publishedAt))}。`),
    ],
    [closeButton("返回计划")],
  );
}

function entry(label: string, detail: string, glyph: string, open: () => void): HTMLButtonElement {
  const button = action("", open, "entry surface");
  button.setAttribute("aria-haspopup", "dialog");
  const symbol = icon(glyph);
  symbol.classList.add("entry-icon");
  const detailText = el("span", label, "entry-label");
  detailText.append(el("small", detail));
  button.append(symbol, detailText, icon("caret-right"));
  return button;
}

let options: readonly CollectionPlanVersion[] | null = null;

interface DraftActions {
  readonly view: () => void;
  readonly discard: () => void;
  readonly openItem: (itemId: string) => void;
  readonly samples: () => void;
  readonly start: (() => void) | null;
}

export function showPlans(
  plans: readonly CollectionPlanVersion[] | null,
  plan: CollectionPlanVersion | null,
  draft: CollectionView | null,
  locked: boolean,
  actions: DraftActions,
): void {
  catalog.replaceChildren();
  picker.hidden = !plans || plans.length < 2;
  if (options !== plans) {
    options = plans;
    controls.selection.replaceChildren();
    for (const item of plans ?? []) {
      const option = el("option", `${item.title} · 第 ${item.version} 版`);
      option.value = item.collectionPlanVersionId;
      controls.selection.append(option);
    }
  }
  controls.selection.disabled = locked;
  const review = draft ? action("查看样本", actions.samples, "secondary") : null;
  if (review) review.disabled = locked;
  if (!plan) {
    if (plans && review) catalog.append(review);
    return;
  }
  controls.selection.value = plan.collectionPlanVersionId;
  const saved =
    draft && sameId(draft.collectionPlanVersionId, plan.collectionPlanVersionId) ? draft : null;
  const list = el("div", undefined, "categories");
  for (const category of categories) {
    const { label, glyph } = categoryLabels[category];
    const count = plan.items.filter((item) => item.category === category).length;
    const button = entry(label, `${count} 题`, glyph, () =>
      showCategory(plan, category, saved, actions.openItem, actions.start),
    );
    button.disabled = locked;
    list.append(button);
  }
  const { min, max } = plan.estimatedMinutes;
  const minutes = min === max ? `${min} 分钟` : `${min}–${max} 分钟`;
  const duration = el("div", undefined, "duration surface");
  duration.append(icon("clock"), el("strong", "预计用时"), el("span", minutes));
  const conditions = action(
    `适用条件 · ${ageRange(plan)} · ${language(plan.locale)}`,
    () => showPlanDetails(plan),
    "conditions",
    "info",
  );
  conditions.setAttribute("aria-haspopup", "dialog");
  catalog.append(list, duration, conditions);
  if (review) {
    const draftActions = el("div", undefined, "dialog-actions plan-draft-actions");
    draftActions.append(review);
    if (saved) {
      const view = action("查看采集草稿", actions.view, "secondary");
      const discard = action("清除草稿", actions.discard, "danger");
      for (const button of [view, discard]) {
        button.setAttribute("aria-haspopup", "dialog");
        button.disabled = locked;
      }
      draftActions.append(view, discard);
      catalog.append(el("p", draftProgress(saved, plan), "saved-progress"));
    }
    catalog.append(draftActions);
  }
}
