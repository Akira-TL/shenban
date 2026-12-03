import { booksPath, type SceneScope } from "./contracts.ts";
import { byId } from "./view.ts";
import { recognitionCollectionPath } from "../recognition-collection/routes.ts";
import { companionPath, fromCompanion, returnToCompanion } from "../companion/routes.ts";

export function mountSceneNavigation(
  scope: () => SceneScope | null,
  idle: () => boolean,
  notice: (value: string) => void,
) {
  const book = byId<HTMLAnchorElement>("scene-books");
  const training = byId<HTMLAnchorElement>("scene-training");
  const companion = byId<HTMLAnchorElement>("scene-companion");
  const growth = byId<HTMLAnchorElement>("scene-growth");
  const profile = byId("scene-profile");
  const back = byId<HTMLAnchorElement>("scene-profile-return");
  const talk = byId<HTMLAnchorElement>("scene-talk");
  const brand = byId<HTMLAnchorElement>("scene-brand");
  const recognition = byId<HTMLAnchorElement>("scene-b01");
  const voice = byId<HTMLAnchorElement>("scene-g01");
  const home = () => {
    if (!fromCompanion(location.search)) return "/" + location.search;
    const query = new URLSearchParams(location.search);
    query.delete("source");
    return query.size ? `/?${query}` : "/";
  };
  const trainingPath = (value: SceneScope | null) =>
    value?.childId ? `/training?${new URLSearchParams({ childId: value.childId })}` : null;
  const companionDestination = (value: SceneScope | null) =>
    value?.childId ? companionPath(value.childId) : null;
  const growthDestination = (value: SceneScope | null) =>
    value?.childId ? `/companion/badges?${new URLSearchParams({ childId: value.childId })}` : null;

  function setEntry(entry: HTMLAnchorElement, path: string | null): void {
    entry.setAttribute("aria-disabled", String(!path));
    if (path) entry.href = path;
    else entry.removeAttribute("href");
  }

  function render(): void {
    const target = scope();
    const available = target !== null && idle();
    const id = location.hash.slice(1);
    const collection = available ? recognitionCollectionPath(target.childId) : null;
    const showing = available && location.pathname === "/" && id === "G01";
    profile.hidden = !showing;
    if (location.pathname === "/") byId("screen-speak").hidden = showing;
    document.body.classList.toggle("scene-profile-open", showing);
    const companionOrigin = showing && fromCompanion(location.search) && target.childId;
    brand.href = talk.href = home();
    back.href = companionOrigin ? companionPath(companionOrigin) : home();
    back.textContent = companionOrigin ? "返回伙伴" : "返回对话";
    setEntry(recognition, collection);
    setEntry(voice, available ? home() + "#G01" : null);
    setEntry(training, available ? trainingPath(target) : null);
    setEntry(companion, available ? companionDestination(target) : null);
    setEntry(growth, available ? growthDestination(target) : null);
    const destination = available ? booksPath(target) : null;
    if (destination) book.href = destination;
    else book.removeAttribute("href");
    book.setAttribute("aria-disabled", String(!book.hasAttribute("href")));
    if (showing) {
      byId("scene-profile-title").textContent = "声线建档";
      byId("scene-profile-status").textContent = companionOrigin
        ? "个人声线采集和合成暂未开放。你可以在对话中使用设备支持的标准音色。"
        : "个人声线采集和合成暂未开放。你可以返回对话，使用设备支持的标准音色。";
    }
    if (collection && location.pathname === "/" && id === "B01") {
      history.replaceState(null, "", home());
      location.assign(collection);
    }
  }
  book.addEventListener("click", (event) => {
    const destination = booksPath(scope());
    if (!idle() || !destination || book.getAttribute("href") !== destination) {
      event.preventDefault();
      render();
      notice("请先核对当前儿童，再打开绘本。");
    }
  });
  training.addEventListener("click", (event) => {
    const destination = trainingPath(scope());
    if (!idle() || !destination || training.getAttribute("href") !== destination) {
      event.preventDefault();
      render();
      notice("请先核对当前儿童，再打开训练中心。");
    }
  });
  companion.addEventListener("click", (event) => {
    const destination = companionDestination(scope());
    if (!idle() || !destination || companion.getAttribute("href") !== destination) {
      event.preventDefault();
      render();
      notice("请先核对当前儿童，再打开我的伙伴。");
    }
  });
  growth.addEventListener("click", (event) => {
    const destination = growthDestination(scope());
    if (!idle() || !destination || growth.getAttribute("href") !== destination) {
      event.preventDefault();
      render();
      notice("请先核对当前儿童，再打开成长记录。");
    }
  });
  recognition.addEventListener("click", (event) => {
    const destination = recognitionCollectionPath(scope()?.childId);
    if (!idle() || !destination || recognition.getAttribute("href") !== destination) {
      event.preventDefault();
      render();
    }
  });
  voice.addEventListener("click", (event) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    if (!scope() || !idle() || !voice.hasAttribute("href")) return;
    history.pushState({ sceneSource: home() }, "", voice.href);
    render();
    byId("scene-profile-title").focus();
  });
  back.addEventListener("click", (event) => {
    const childId = scope()?.childId;
    if (childId && idle() && location.hash === "#G01" && fromCompanion(location.search)) {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      returnToCompanion(childId);
      return;
    }
    event.preventDefault();
    if (history.state?.sceneSource === home()) history.back();
    else {
      history.replaceState(null, "", home());
      render();
      byId("speak-title").focus();
    }
  });
  byId("scene-nav").addEventListener("click", (event) => {
    const target =
      event.target instanceof Element
        ? event.target.closest<HTMLButtonElement>("[data-unavailable]")
        : null;
    if (target?.dataset.unavailable) notice(target.dataset.unavailable);
  });
  window.addEventListener("hashchange", render);
  return render;
}
