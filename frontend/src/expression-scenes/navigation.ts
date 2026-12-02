import { booksPath, type SceneScope } from "./contracts.ts";
import { byId } from "./view.ts";

export function mountSceneNavigation(
  scope: () => SceneScope | null,
  idle: () => boolean,
  notice: (value: string) => void,
) {
  const book = byId<HTMLAnchorElement>("scene-books");
  const profile = byId("scene-profile");
  const back = byId<HTMLAnchorElement>("scene-profile-return");
  const talk = byId<HTMLAnchorElement>("scene-talk");
  const brand = byId<HTMLAnchorElement>("scene-brand");
  const entries = [
    byId<HTMLAnchorElement>("scene-b01"),
    byId<HTMLAnchorElement>("scene-g01"),
  ] as const;
  const home = () => "/" + location.search;

  function render(): void {
    const target = scope();
    const available = target !== null && idle();
    const id = location.hash.slice(1);
    const showing = available && location.pathname === "/" && (id === "B01" || id === "G01");
    profile.hidden = !showing;
    if (location.pathname === "/") byId("screen-speak").hidden = showing;
    document.body.classList.toggle("scene-profile-open", showing);
    brand.href = talk.href = back.href = home();
    for (const [index, entry] of entries.entries()) {
      entry.setAttribute("aria-disabled", String(!available));
      if (available) entry.href = home() + (index === 0 ? "#B01" : "#G01");
      else entry.removeAttribute("href");
    }
    const destination = available ? booksPath(target) : null;
    if (destination) book.href = destination;
    else book.removeAttribute("href");
    book.setAttribute("aria-disabled", String(!book.hasAttribute("href")));
    if (showing) {
      byId("scene-profile-title").textContent = id === "B01" ? "语音档案" : "声线建档";
      byId("scene-profile-status").textContent =
        id === "B01"
          ? "个性化识别采集暂未开放。你可以返回对话，继续使用已开放的表达方式。"
          : "个人声线采集和合成暂未开放。你可以返回对话，使用设备支持的标准音色。";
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
  entries.forEach((entry) =>
    entry.addEventListener("click", (event) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      if (!scope() || !idle() || !entry.hasAttribute("href")) return;
      history.pushState({ sceneSource: home() }, "", entry.href);
      render();
      byId("scene-profile-title").focus();
    }),
  );
  back.addEventListener("click", (event) => {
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
