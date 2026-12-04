import "@phosphor-icons/web/duotone/style.css";

const destinations = [
  ["/", "对话", "chat-circle"],
  ["/training", "训练", "check-circle"],
  ["/books", "绘本", "book-open"],
  ["/companion/badges", "成长", "star"],
  ["/companion", "我的", "user"],
] as const;

export function showChildNavigation(childId: string | null, current: "成长" | "我的"): void {
  const nav = document.querySelector<HTMLElement>(".child-page-nav");
  if (!nav) return;
  nav.replaceChildren();
  nav.hidden = !childId;
  if (!childId) return;
  const query = new URLSearchParams({ childId });
  for (const [path, label, glyph] of destinations) {
    const link = document.createElement("a");
    link.href = `${path}?${query}`;
    if (label === current) link.setAttribute("aria-current", "page");
    const icon = document.createElement("i");
    icon.className = `ph-duotone ph-${glyph}`;
    icon.setAttribute("aria-hidden", "true");
    link.append(icon, label);
    nav.append(link);
  }
}
