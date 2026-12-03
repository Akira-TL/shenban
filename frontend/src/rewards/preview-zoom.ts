import { element } from "./view.ts";

export function previewZoom(
  artwork: HTMLElement,
  initial: number,
  onChange: (zoom: number) => void,
): HTMLElement {
  const controls = element("div", undefined, "rewards-zoom");
  const label = element("label", "放大二维预览");
  const scale = element("input");
  scale.id = "rewards-preview-scale";
  scale.type = "range";
  scale.min = "1";
  scale.max = "2";
  scale.step = "0.1";
  label.htmlFor = scale.id;
  const readout = element("output");
  readout.htmlFor.add(scale.id);
  controls.append(label, scale, readout);

  const pointers = new Map<number, PointerEvent>();
  let start: { readonly distance: number; readonly zoom: number } | null = null;
  let zoom = initial;

  function update(value: number): void {
    const next = Math.round(Math.min(2, Math.max(1, value)) * 10) / 10;
    if (next === zoom && readout.value) return;
    zoom = next;
    artwork.style.setProperty("--preview-scale", String(zoom));
    scale.value = String(zoom);
    readout.value = `${zoom.toFixed(1)} 倍`;
    onChange(zoom);
  }

  function track(event: PointerEvent): void {
    if (!pointers.has(event.pointerId)) return;
    pointers.set(event.pointerId, event);
    const [first, second] = pointers.values();
    if (!first || !second) return;
    const distance = Math.hypot(first.clientX - second.clientX, first.clientY - second.clientY);
    if (distance === 0) return;
    start ??= { distance, zoom };
    update((start.zoom * distance) / start.distance);
  }

  function release(event: PointerEvent): void {
    if (pointers.delete(event.pointerId)) start = null;
  }

  artwork.classList.add("rewards-stage-zoomable");
  artwork.addEventListener("pointerdown", (event) => {
    if (event.pointerType !== "touch" || pointers.size === 2) return;
    artwork.setPointerCapture(event.pointerId);
    pointers.set(event.pointerId, event);
    track(event);
  });
  artwork.addEventListener("pointermove", track);
  artwork.addEventListener("pointerup", release);
  artwork.addEventListener("pointercancel", release);
  artwork.addEventListener("lostpointercapture", release);
  scale.addEventListener("input", () => {
    start = null;
    update(scale.valueAsNumber);
  });
  update(initial);
  return controls;
}
