import { sameId } from "../../grants/api/primitives.ts";
import type { ChildBinding } from "../api/transport.ts";
import { practicePath, scenarioPath } from "../routes.ts";
import { ScenarioEditor } from "../scenario-editor.ts";
import { showQuestion, ui, versionCard } from "../view.ts";
import type { ScenarioOfflineCache } from "./offline-cache.ts";

export interface ScenarioTarget {
  readonly contentVersionId: string | null;
  readonly taskInstanceId: string | null;
  readonly trainingSessionId: string | null;
  readonly itemId: string | null;
}

const catalog = practicePath("scenarios");

export function linkScenarioPages(navigate: () => void, restore: () => void): void {
  ui.title.tabIndex = -1;
  ui.root.addEventListener("click", (event) => {
    if (
      event.defaultPrevented ||
      event.button !== 0 ||
      event.altKey ||
      event.ctrlKey ||
      event.metaKey ||
      event.shiftKey ||
      !(event.target instanceof Element)
    )
      return;
    const anchor = event.target.closest<HTMLAnchorElement>("a[href]");
    if (!anchor || anchor.target || anchor.download) return;
    const url = new URL(anchor.href);
    if (
      url.origin !== location.origin ||
      (url.pathname !== catalog && url.pathname !== scenarioPath)
    )
      return;
    event.preventDefault();
    history.pushState(history.state, "", url);
    navigate();
    ui.title.focus();
  });
  window.addEventListener("popstate", restore);
}

export function showCachedScenarios(
  cache: ScenarioOfflineCache,
  child: ChildBinding | undefined,
  target: ScenarioTarget,
  signal: AbortSignal,
  reconnected = false,
): void {
  const versions = cache.list(child);
  const { contentVersionId, itemId } = target;
  const content = contentVersionId
    ? versions.find((entry) => sameId(entry.versionId, contentVersionId))
    : undefined;
  let index =
    content && itemId ? content.items.findIndex((item) => sameId(item.itemId, itemId)) : 0;
  const item = content?.items[index];
  if (contentVersionId) {
    ui.back.href = catalog;
    ui.back.setAttribute("aria-label", "返回情景选择");
  }
  ui.reload.hidden = false;
  ui.reload.textContent = reconnected ? "开始练习" : "联网后重试";
  if (reconnected) {
    ui.message.textContent = "已重新核对儿童模式和情景内容。准备好后可以开始练习。";
  } else if (item) {
    ui.message.textContent = "可以先看题。联网核对后才能录音、提交回答或结束练习。";
  } else {
    ui.message.textContent = contentVersionId
      ? "本次题目没有可用缓存，可以联网重试。"
      : versions.length
        ? "可以先看本次已经加载的情景。"
        : "本次没有可用的情景缓存，请联网重试。";
  }

  if (!content || !item || !contentVersionId || !child) {
    if (versions.length) {
      ui.catalogTitle.textContent = "本次已加载的情景";
      ui.catalog.hidden = false;
      ui.modes.hidden = true;
      ui.versions.replaceChildren(
        ...versions.map((entry) => {
          const hasIllustration = entry.items.some((step) => step.imageAssetId !== null);
          const cover = hasIllustration ? cache.cover(child, entry.versionId) : undefined;
          return versionCard("scenarios", entry, cover);
        }),
      );
    }
    return;
  }

  ui.root.dataset.scenarioOffline = reconnected ? "reconnected" : "";
  ui.exercise.hidden = false;
  const drafts = cache.drafts(child, { ...target, contentVersionId });
  if (drafts) ui.message.textContent = "离线文字只暂留在当前页面。联网核对后可确认提交。";
  const editor = new ScenarioEditor(signal, { drafts, redraw: () => editor.update(!!drafts) });
  signal.addEventListener("abort", () => editor.dispose(), { once: true });

  const show = (step: number, focus = false): void => {
    if (signal.aborted || !cache.list(child).includes(content)) return;
    const question = content.items[step];
    if (!question) return;
    index = step;
    const imageUrl = cache.illustration(child, content.versionId, question.imageAssetId);
    showQuestion(content, { ...question, imageUrl }, index, false, () => {});
    ui.course.textContent = `${content.title} · ${reconnected ? "情景预览" : "离线预览"}`;
    ui.previous.disabled = index === 0;
    ui.next.disabled = index + 1 === content.items.length;
    editor.show(question);
    editor.update(!!drafts);
    if (focus) {
      const url = new URL(location.href);
      url.searchParams.set("itemId", question.itemId);
      history.replaceState(history.state, "", url);
      ui.target.focus();
    }
  };
  ui.previous.addEventListener("click", () => show(index - 1, true), { signal });
  ui.next.addEventListener("click", () => show(index + 1, true), { signal });
  show(index);
}
