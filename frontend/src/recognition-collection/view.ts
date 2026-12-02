import { action, el, icon } from "../reading/ui/dom.ts";
import { sameId } from "../grants/api/primitives.ts";
import {
  categories,
  type Category,
  type CollectionPlanVersion,
  type CollectionView,
} from "./contracts.ts";

const descriptions: ReadonlyMap<string, readonly [string, string]> = new Map([
  ["recognition", ["识别发音", "经确认的语音样本可以帮助声伴学习你熟悉的发音方式。"]],
  ["practice", ["练习建议", "经确认的语音样本可为后续的发音练习建议提供参考。"]],
  ["progress", ["逐步完善", "采集可以分几次完成，已经确认的题目会计入这份草稿。"]],
]);

const categoryLabels: Readonly<Record<Category, { label: string; glyph: string }>> = {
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
};

export function showScreen(plan: boolean, focus: boolean): void {
  page.classList.toggle("plan-screen", plan);
  profile.hidden = plan;
  planPage.hidden = !plan;
  heading.textContent = plan ? "语音采集计划" : "语音档案";
  document.title = `${heading.textContent} · 声伴`;
  controls.back.setAttribute("aria-label", plan ? "返回语音档案" : "返回对话");
  if (focus) {
    heading.focus({ preventScroll: true });
    window.scrollTo(0, 0);
  }
}

export function showFeedback(message: string, retry: boolean): void {
  if (feedback.textContent !== message) feedback.textContent = message;
  feedback.hidden = !message;
  controls.retry.hidden = !retry;
  control("collection-state").hidden = !message && !retry;
}

function showDialog(title: string, content: Node[], buttons: HTMLButtonElement[]): void {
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

for (const button of profile.querySelectorAll<HTMLButtonElement>("[data-benefit]")) {
  button.addEventListener("click", () => {
    const benefit = descriptions.get(button.dataset.benefit ?? "");
    if (benefit) showDialog(benefit[0], [el("p", benefit[1])], [closeButton()]);
  });
}

function closeButton(label = "关闭"): HTMLButtonElement {
  return action(label, closeDialog, "secondary");
}

function draftProgress(draft: CollectionView, plan: CollectionPlanVersion | null): string {
  const count = draft.confirmedItemIds.length;
  return plan ? `已确认 ${count} / ${plan.items.length} 题` : `已确认 ${count} 题`;
}

export function showDraftCard(
  draft: CollectionView | null,
  plan: CollectionPlanVersion | null,
  locked: boolean,
  open: () => void,
  discard: () => void,
): void {
  draftCard.replaceChildren();
  if (!draft) return;
  const card = el("div", undefined, "surface draft-card");
  card.append(el("h3", "有一份未完成的采集草稿"));
  card.append(el("p", draftProgress(draft, plan)));
  if (plan) card.append(el("p", plan.title));
  const buttons = el("div", undefined, "dialog-actions");
  const openDraft = action("打开草稿", open, "secondary");
  const clearDraft = action("清除草稿", discard, "danger");
  openDraft.disabled = clearDraft.disabled = locked;
  clearDraft.setAttribute("aria-haspopup", "dialog");
  buttons.append(openDraft, clearDraft);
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

export function showDraft(draft: CollectionView, plan: CollectionPlanVersion | null): void {
  const content = [el("p", draftProgress(draft, plan))];
  if (plan) {
    content.unshift(el("p", `${plan.title} · 第 ${plan.version} 版`));
    const confirmed = new Set(draft.confirmedItemIds.map((id) => id.toLowerCase()));
    const next = plan.items.find((item) => !confirmed.has(item.itemId.toLowerCase()));
    if (next) content.push(el("p", `下一类题目为${categoryLabels[next.category].label}。`));
    content.push(el("p", "草稿已保存，录音流程开放后可以继续。"));
  } else {
    content.push(el("p", "这份草稿关联的计划版本当前不可用。"));
  }
  showDialog("采集草稿", content, [closeButton()]);
}

function showCategory(
  plan: CollectionPlanVersion,
  category: Category,
  draft: CollectionView | null,
): void {
  const label = categoryLabels[category].label;
  const items = plan.items.filter((item) => item.category === category);
  const confirmed = new Set(draft?.confirmedItemIds.map((id) => id.toLowerCase()));
  const list = el("ol", undefined, "item-list");
  for (const item of items) {
    const row = el("li", item.text);
    if (confirmed.has(item.itemId.toLowerCase())) row.append(el("small", "已确认"));
    list.append(row);
  }
  const count = items.length ? `共 ${items.length} 题` : "这个计划没有这类题目。";
  showDialog(label, items.length ? [el("p", count), list] : [el("p", count)], [
    closeButton("返回计划"),
  ]);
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

export function showPlans(
  plans: readonly CollectionPlanVersion[] | null,
  plan: CollectionPlanVersion | null,
  draft: CollectionView | null,
  locked: boolean,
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
  if (!plan) return;
  controls.selection.value = plan.collectionPlanVersionId;
  const saved =
    draft && sameId(draft.collectionPlanVersionId, plan.collectionPlanVersionId) ? draft : null;
  const list = el("div", undefined, "categories");
  for (const category of categories) {
    const { label, glyph } = categoryLabels[category];
    const count = plan.items.filter((item) => item.category === category).length;
    list.append(entry(label, `${count} 题`, glyph, () => showCategory(plan, category, saved)));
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
  if (saved) catalog.append(el("p", draftProgress(saved, plan), "saved-progress"));
}
