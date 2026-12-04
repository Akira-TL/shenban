import "./stage.css";

export function expressionIcon(name: string): HTMLElement {
  const icon = document.createElement("i");
  icon.className = `ph-duotone ph-${name}`;
  icon.setAttribute("aria-hidden", "true");
  return icon;
}

export function expressionBack(label: string): HTMLButtonElement {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "expression-back";
  button.setAttribute("aria-label", label);
  button.title = label;
  button.append(expressionIcon("caret-left"));
  return button;
}

export function expressionHeader(
  title: string | HTMLElement,
  back?: HTMLButtonElement,
): HTMLElement {
  const header = document.createElement("header");
  const heading = typeof title === "string" ? document.createElement("strong") : title;
  if (typeof title === "string") heading.textContent = title;
  header.className = "expression-header";
  if (back) header.append(back);
  header.append(heading);
  return header;
}

export function expressionArt(existing?: HTMLImageElement): HTMLDivElement {
  const panel = document.createElement("div");
  const image = existing ?? new Image(1536, 1024);
  if (!existing) image.src = "/assets/brand/companion.png";
  image.classList.remove("hero-art");
  image.alt = "";
  image.decoding = "async";
  panel.className = "expression-art";
  panel.append(image);
  return panel;
}
