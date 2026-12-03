import { control, icon } from "../training-delivery/page.ts";
import type { ContentVersion, PracticeContent, PracticeItem } from "./api/catalog.ts";
import { attemptLabels } from "./api/sessions.ts";
import type { TrainingAttempt } from "./api/sessions.ts";
import { mountSyllableChoices } from "./interactions/syllable-choices.ts";
import { feedbackHref, practiceHref } from "./routes.ts";
import type { PracticeKind } from "./routes.ts";

export const ui = {
  root: control("practice-root", HTMLElement),
  back: control("practice-back", HTMLAnchorElement),
  title: control("practice-title", HTMLHeadingElement),
  status: control("practice-status", HTMLElement),
  message: control("practice-message", HTMLParagraphElement),
  reload: control("practice-reload", HTMLButtonElement),
  activate: control("practice-activate", HTMLAnchorElement),
  catalog: control("practice-catalog", HTMLElement),
  catalogTitle: control("practice-catalog-title", HTMLHeadingElement),
  scenarioCategories: control("scenario-categories", HTMLDivElement),
  modes: control("practice-modes", HTMLElement),
  versions: control("practice-versions", HTMLUListElement),
  catalogMessage: control("practice-catalog-message", HTMLParagraphElement),
  more: control("practice-more", HTMLButtonElement),
  exercise: control("practice-exercise", HTMLElement),
  course: control("practice-course", HTMLSpanElement),
  position: control("practice-position", HTMLSpanElement),
  progress: control("practice-progress", HTMLProgressElement),
  target: control("practice-target", HTMLHeadingElement),
  pinyin: control("practice-pinyin", HTMLParagraphElement),
  wordImage: control("practice-word-image", HTMLDivElement),
  illustration: control("practice-illustration", HTMLDivElement),
  mouth: control("practice-mouth", HTMLDivElement),
  hint: control("practice-hint", HTMLParagraphElement),
  hintTitle: control("practice-hint-title", HTMLHeadingElement),
  hintOpen: control("practice-hint-open", HTMLButtonElement),
  choices: control("practice-choices", HTMLDivElement),
  demo: control("practice-demo", HTMLButtonElement),
  demoLabel: control("practice-demo-label", HTMLSpanElement),
  demoCompanion: control("practice-demo-companion", HTMLDivElement),
  demoCompanionStatus: control("practice-demo-companion-status", HTMLParagraphElement),
  slow: control("practice-slow", HTMLButtonElement),
  mic: control("practice-mic", HTMLButtonElement),
  hold: control("practice-scenario-hold", HTMLButtonElement),
  micIcon: control("practice-mic-icon", HTMLElement),
  micLabel: control("practice-mic-label", HTMLSpanElement),
  duration: control("practice-duration", HTMLSpanElement),
  mediaStatus: control("practice-media-status", HTMLParagraphElement),
  submit: control("practice-submit", HTMLButtonElement),
  empty: control("practice-empty", HTMLButtonElement),
  cancel: control("practice-cancel", HTMLButtonElement),
  retry: control("practice-retry", HTMLButtonElement),
  receipt: control("practice-receipt", HTMLAnchorElement),
  attemptStatus: control("practice-attempt-status", HTMLParagraphElement),
  previous: control("practice-previous", HTMLButtonElement),
  next: control("practice-next", HTMLButtonElement),
  skip: control("practice-skip", HTMLButtonElement),
  finish: control("practice-finish", HTMLButtonElement),
  rest: control("practice-rest", HTMLButtonElement),
  paused: control("practice-paused", HTMLElement),
  pausedMessage: control("practice-paused-message", HTMLParagraphElement),
  reminder: control("practice-rest-reminder", HTMLParagraphElement),
  resume: control("practice-resume", HTMLButtonElement),
  feedback: control("practice-feedback", HTMLElement),
  feedbackStatus: control("practice-feedback-status", HTMLHeadingElement),
  feedbackItem: control("practice-feedback-item", HTMLParagraphElement),
  reasons: control("practice-feedback-reasons", HTMLUListElement),
  again: control("practice-feedback-again", HTMLAnchorElement),
  feedbackNext: control("practice-feedback-next", HTMLAnchorElement),
  feedbackFinish: control("practice-feedback-finish", HTMLAnchorElement),
};

const syllableChoices = mountSyllableChoices(ui.choices);
const initialLetterEnter = "practice-initial-letter-enter";
let displayedInitial: { readonly content: PracticeContent; readonly itemId: string } | null = null;

export function versionCard(
  kind: PracticeKind,
  version: ContentVersion,
  offlineCover?: string | null,
): HTMLLIElement {
  const card = document.createElement("li");
  card.className = "delivery-card";
  const caption = document.createElement("div");
  const name = document.createElement("h3");
  const details = document.createElement("p");
  name.textContent = version.title;
  details.textContent = `第 ${version.version} 版 · ${version.itemCount} 题`;
  caption.append(name, details);
  if (offlineCover) {
    const cover = document.createElement("div");
    cover.className = "practice-scenario-cover";
    showImage(cover, offlineCover, `${version.title}的情景插画`);
    caption.prepend(cover);
  } else if (offlineCover === null) {
    const notice = document.createElement("p");
    notice.textContent = "暂无已缓存的插画。";
    caption.append(notice);
  }
  if (!version.available || !version.itemCount) {
    const unavailable = document.createElement("span");
    unavailable.className = "delivery-tag";
    unavailable.textContent = version.available ? "暂无题目" : "媒体暂不可用";
    card.append(caption, unavailable);
  } else {
    const open = document.createElement("a");
    open.href = practiceHref(kind, { contentVersionId: version.versionId });
    open.append(caption, icon("caret-right"));
    card.append(open);
  }
  return card;
}

function showImage(
  container: HTMLDivElement,
  url: string | null,
  label: string,
  message = `${label}暂不可用。`,
): void {
  const unavailable = document.createElement("p");
  unavailable.className = "practice-message";
  unavailable.textContent = message;
  if (!url) {
    container.replaceChildren(unavailable);
    return;
  }
  const image = document.createElement("img");
  image.alt = label;
  image.decoding = "async";
  image.addEventListener(
    "error",
    () => {
      if (image.parentNode === container) container.replaceChildren(unavailable);
    },
    { once: true },
  );
  container.replaceChildren(image);
  image.src = url;
}

export type ScenarioIllustrationLoader = (
  assetId: string,
  onlineUrl: string,
) => Promise<string | null>;

function showScenarioIllustration(
  item: Extract<PracticeItem, { readonly kind: "scenario" }>,
  load?: ScenarioIllustrationLoader,
): void {
  const { illustration } = ui;
  const label = "本题插画";
  if (!load || !item.imageUrl || !item.imageAssetId) {
    const preview = ui.root.dataset.scenarioOffline;
    const message =
      preview === "reconnected"
        ? "本题插画未缓存，可开始练习后重试。"
        : "本题插画未缓存，联网后可重试。";
    showImage(
      illustration,
      item.imageUrl,
      label,
      !item.imageUrl && preview !== undefined ? message : undefined,
    );
    return;
  }
  const loading = document.createElement("p");
  loading.className = "practice-message";
  loading.textContent = "正在读取本题插画…";
  illustration.replaceChildren(loading);
  const show = (url: string | null) => {
    if (loading.parentNode === illustration) showImage(illustration, url, label);
  };
  void load(item.imageAssetId, item.imageUrl).then(show, () => show(null));
}

export function cancelInitialQuestionFade(): void {
  ui.target.querySelector(`.${initialLetterEnter}`)?.classList.remove(initialLetterEnter);
}

function showTarget(content: PracticeContent, item: PracticeItem, index: number): void {
  const previous = displayedInitial;
  const current =
    content.kind === "initials" &&
    content.available &&
    item.kind === "phoneme" &&
    content.items[index] === item
      ? { content, itemId: item.itemId.toLowerCase() }
      : null;
  displayedInitial = current;

  if (!current || previous?.content !== content) cancelInitialQuestionFade();
  if (
    current &&
    previous?.content === content &&
    previous.itemId !== current.itemId &&
    !ui.exercise.hidden
  ) {
    const letter = document.createElement("span");
    letter.textContent = item.text;
    letter.className = initialLetterEnter;
    ui.target.replaceChildren(letter);
    const [animation] = letter.getAnimations?.() ?? [];
    const finish = () => letter.classList.remove(initialLetterEnter);
    if (animation) void animation.finished.then(finish, finish);
    else finish();
  } else if (ui.target.textContent !== item.text) {
    ui.target.textContent = item.text;
  }
}

export function showQuestion(
  content: PracticeContent,
  item: PracticeItem,
  index: number,
  hasTask: boolean,
  choose: (item: PracticeItem) => void,
  chooseWords?: () => void,
  loadIllustration?: ScenarioIllustrationLoader,
): void {
  ui.course.textContent = `${hasTask ? "计划任务" : "自由练习"} · ${content.title}`;
  ui.position.textContent = `第 ${index + 1} / ${content.items.length} 题`;
  ui.progress.max = content.items.length;
  ui.progress.value = index + 1;
  showTarget(content, item, index);
  ui.pinyin.textContent = item.pinyin;
  ui.pinyin.hidden = !item.pinyin || (content.kind !== "words" && item.pinyin === item.text);
  ui.hint.textContent = item.mouthHint;
  ui.hintTitle.textContent = item.kind === "scenario" ? "交流提示" : "口型提示";
  ui.hintOpen.hidden =
    (content.kind !== "initials" && content.kind !== "finals") || !item.mouthHint;

  const words = content.kind === "words";
  const picture = words ? ui.wordImage : ui.illustration;
  ui.wordImage.hidden = !words;
  ui.illustration.hidden = words || (item.kind === "scenario" && !item.imageAssetId);
  if (picture.hidden) picture.replaceChildren();
  else if (item.kind === "scenario") showScenarioIllustration(item, loadIllustration);
  else showImage(picture, item.imageUrl, "本题图片");
  ui.mouth.hidden = item.mouthImageAssetId === null;
  if (ui.mouth.hidden) ui.mouth.replaceChildren();
  else showImage(ui.mouth, item.mouthImageUrl, "本题口型图");

  const syllables = content.kind === "syllables";
  const showSyllables = syllables && content.items.length > 1;
  const wordsMenu = words && chooseWords && content.items.length > 0;
  ui.demoCompanion.hidden = !syllables;
  ui.choices.hidden = !showSyllables && !wordsMenu;
  ui.choices.setAttribute("aria-label", words ? "词语选择" : "切换音节");
  if (showSyllables) {
    syllableChoices.show(content, index, choose);
    return;
  }
  syllableChoices.clear();
  if (wordsMenu) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "delivery-button";
    button.textContent = "选择词语";
    button.setAttribute("aria-haspopup", "dialog");
    button.addEventListener("click", chooseWords);
    ui.choices.append(button);
  }
}

export function showAttempt(attempt: TrainingAttempt | undefined): void {
  ui.receipt.hidden = !attempt;
  ui.attemptStatus.textContent = attempt ? attemptLabel(attempt) : "";
  if (attempt) ui.receipt.href = feedbackHref(attempt.trainingSessionId, attempt.attemptId);
  else ui.receipt.removeAttribute("href");
}

export function attemptLabel(attempt: TrainingAttempt): string {
  if (
    attempt.status === "invalid" &&
    attempt.reasons.some((reason) => reason === "NO_AUDIO" || reason === "SILENT_RECORDING")
  )
    return "没有收到有声录音";
  return attempt.status === "invalid" && attempt.reasons.includes("RECORDING_PROCESSING_FAILED")
    ? "录音处理失败"
    : attemptLabels[attempt.status];
}

export function clearQuestion(): void {
  displayedInitial = null;
  for (const picture of [ui.wordImage, ui.illustration, ui.mouth]) {
    picture.querySelector("img")?.removeAttribute("src");
    picture.replaceChildren();
  }
  ui.target.textContent = ui.pinyin.textContent = ui.hint.textContent = "";
  ui.course.textContent = ui.position.textContent = "";
  syllableChoices.clear();
  ui.demoCompanion.hidden = true;
  ui.demoCompanion.removeAttribute("data-playing");
  ui.demoCompanionStatus.textContent = "";
  showAttempt(undefined);
}
