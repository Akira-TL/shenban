export function element<K extends keyof HTMLElementTagNameMap>(
  type: K,
  text = "",
  className = "",
): HTMLElementTagNameMap[K] {
  const result = document.createElement(type);
  if (text) result.textContent = text;
  if (className) result.className = className;
  return result;
}

export function button(label: string, activate: () => void, primary = false): HTMLButtonElement {
  const result = element("button", label, primary ? "plan-button plan-primary" : "plan-button");
  result.type = "button";
  result.addEventListener("click", activate);
  return result;
}

export function link(label: string, href: string, primary = false): HTMLAnchorElement {
  const result = element("a", label, primary ? "plan-button plan-primary" : "plan-button");
  result.href = href;
  return result;
}

export function live(text = ""): HTMLParagraphElement {
  const result = element("p", text, "sample-message");
  result.setAttribute("role", "status");
  return result;
}

export function labelled(title: string, control: HTMLElement): HTMLLabelElement {
  const result = element("label", title, "sample-field");
  result.append(control);
  return result;
}

export function dateTime(value: string): string {
  return new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium", timeStyle: "short" }).format(
    new Date(value),
  );
}
