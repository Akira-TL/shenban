import { expressionArt, expressionHeader } from "../expression-confirmation/stage.ts";
import { elements } from "../view.ts";

export function mountPlaybackLayout(meter: HTMLElement): HTMLElement {
  const screen = document.querySelector<HTMLElement>("#screen-show")!;
  const title = screen.querySelector<HTMLElement>("#show-title")!;
  const image = screen.querySelector<HTMLImageElement>(".hero-art")!;
  const panel = screen.querySelector<HTMLElement>(".show-panel")!;
  const actions = panel.querySelector<HTMLElement>(".show-actions")!;
  const card = document.createElement("div");

  title.textContent = "表达内容已确认";
  card.className = "expression-panel c06-card";
  card.append(elements.confirmed, meter);
  panel.className = "c06-panel";
  panel.prepend(card);
  actions.classList.add("expression-actions");
  for (const button of actions.querySelectorAll("button")) {
    button.classList.add(button === elements.next ? "expression-primary" : "expression-secondary");
  }

  screen.classList.add("expression-stage", "expression-page");
  screen.replaceChildren(
    expressionHeader("声伴"),
    elements.speak,
    title,
    panel,
    expressionArt(image),
    actions,
  );
  return card;
}
