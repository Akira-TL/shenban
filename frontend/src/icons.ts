const names = {
  mic: "ph-microphone",
  square: "ph-stop",
  "loader-circle": "ph-circle-notch",
  "volume-2": "ph-speaker-high",
} as const;

export function setIcon(container: HTMLElement, name: keyof typeof names): void {
  const icon = document.createElement("i");
  icon.className = `ph-duotone ${names[name]}`;
  icon.setAttribute("aria-hidden", "true");
  container.replaceChildren(icon);
}
