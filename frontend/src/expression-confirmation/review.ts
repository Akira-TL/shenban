import { elements } from "../view.ts";
import { expressionArt, expressionBack, expressionHeader, expressionIcon } from "./stage.ts";

export function mountReviewLayout(candidates: HTMLFieldSetElement): HTMLElement {
  const screen = document.querySelector<HTMLElement>("#screen-review")!;
  const title = screen.querySelector<HTMLElement>("#review-title")!;
  const image = screen.querySelector<HTMLImageElement>(".hero-art")!;
  const panel = screen.querySelector<HTMLElement>(".review-panel")!;
  const actions = panel.querySelector<HTMLElement>(".review-actions")!;
  const back = expressionBack("返回对话");
  back.addEventListener("click", () => elements.navExpress.click());

  const card = document.createElement("div");
  card.className = "expression-panel c04-card";
  elements.draftSource.classList.add("expression-sr-only");
  elements.draft.rows = 1;
  elements.listen.replaceChildren(expressionIcon("speaker-high"));
  elements.listen.setAttribute("aria-label", "听听原录音");
  elements.listen.title = "听听原录音";
  card.append(elements.draftSource, elements.draft, elements.listen);

  panel.className = "c04-content";
  panel.replaceChildren(card, candidates, elements.editHint, elements.original);
  elements.confirm.classList.add("expression-primary");
  elements.confirm.replaceChildren(expressionIcon("check"), "对，就是这个");
  elements.modifyDraft.classList.add("expression-secondary");
  elements.modifyDraft.textContent = "不是，我要修改";
  actions.querySelector("#review-reload")?.classList.add("expression-secondary");
  actions.className = "expression-actions";

  screen.classList.add("expression-stage", "expression-page");
  screen.replaceChildren(
    expressionHeader("声伴", back),
    title,
    panel,
    expressionArt(image),
    actions,
  );
  return title;
}
