export function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  text?: string,
  cls?: string,
): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}
export function icon(name: string): HTMLElement {
  const i = el("i", undefined, `ph-duotone ph-${name}`);
  i.setAttribute("aria-hidden", "true");
  return i;
}
export function action(
  label: string,
  run: () => void,
  cls = "",
  glyph?: string,
): HTMLButtonElement {
  const b = el("button", undefined, cls);
  b.type = "button";
  if (glyph) b.append(icon(glyph));
  b.append(label);
  b.addEventListener("click", run);
  return b;
}
export function link(label: string, url: string, cls = "", glyph?: string): HTMLAnchorElement {
  const a = el("a", undefined, cls);
  a.href = url;
  if (glyph) a.append(icon(glyph));
  a.append(label);
  return a;
}
export function notice(message: string): HTMLElement {
  const node = el("p", message, "notice");
  node.setAttribute("role", "status");
  return node;
}
export function picture(url: string, alt: string, cls: string): HTMLElement {
  const wrap = el("div", undefined, cls);
  const img = el("img");
  img.alt = alt;
  img.src = url;
  img.addEventListener(
    "error",
    () => {
      const fallback = el("span", alt + "暂时无法加载", "image-failed");
      wrap.replaceChildren(fallback);
    },
    { once: true },
  );
  wrap.append(img);
  return wrap;
}
export function top(title: string, back: string, extra?: HTMLElement): HTMLElement {
  const header = el("header");
  const a = link("返回", back, "back", "caret-left");
  header.append(a, el("h1", title), extra ?? el("span"));
  return header;
}
export function confirmAction(
  title: string,
  message: string,
  label: string,
  accept: () => void,
): void {
  const dialog = el("dialog");
  const heading = el("h2", title);
  heading.tabIndex = -1;
  heading.id = "reading-confirm-title";
  dialog.setAttribute("aria-labelledby", heading.id);
  const restore = document.activeElement;
  const cancel = action("继续编辑", () => dialog.close());
  dialog.append(
    heading,
    el("p", message),
    cancel,
    action(
      label,
      () => {
        dialog.close();
        accept();
      },
      "primary",
    ),
  );
  dialog.addEventListener(
    "close",
    () => {
      dialog.remove();
      if (restore instanceof HTMLElement && restore.isConnected) restore.focus();
    },
    { once: true },
  );
  document.body.append(dialog);
  dialog.showModal();
  heading.focus();
}
