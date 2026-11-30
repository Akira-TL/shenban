import type {
  AvatarCatalog,
  AvatarPickerOptions,
  AvatarSelection,
  AvatarSource,
  CatalogAvatar,
} from "./types.ts";

type IconName = "sparkle" | "image" | "camera" | "close" | "check";

const iconPaths: Readonly<Record<IconName, readonly string[]>> = {
  sparkle: ["m12 3 2.7 6.3L21 12l-6.3 2.7L12 21l-2.7-6.3L3 12l6.3-2.7L12 3Z"],
  image: [
    "M5 3h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2Z",
    "m3 16 5-5 4 4 3-3 6 6",
    "M16 7h.01",
  ],
  camera: [
    "M8 5 9.5 3h5L16 5h3a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h3Z",
    "M16 13a4 4 0 1 1-8 0 4 4 0 0 1 8 0Z",
  ],
  close: ["m6 6 12 12", "M18 6 6 18"],
  check: ["m5 12 4 4L19 6"],
};

function element<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const value = document.createElement(tag);
  value.className = className;
  if (text !== undefined) value.textContent = text;
  return value;
}

function icon(name: IconName): SVGSVGElement {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.7");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  for (const data of iconPaths[name]) {
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("d", data);
    svg.append(path);
  }
  return svg;
}

export function button(label: string, variant = "secondary"): HTMLButtonElement {
  const value = element("button", `sb-avatar-button sb-avatar-button--${variant}`, label);
  value.type = "button";
  return value;
}

export interface PickerView {
  readonly dialog: HTMLDialogElement;
  readonly close: HTMLButtonElement;
  readonly cancel: HTMLButtonElement;
  readonly confirm: HTMLButtonElement;
  readonly sources: Readonly<Record<AvatarSource, HTMLButtonElement>>;
  readonly content: HTMLDivElement;
  readonly status: HTMLParagraphElement;
  readonly error: HTMLParagraphElement;
  readonly selection: HTMLParagraphElement;
}

export function createPickerView(
  id: string,
  current: AvatarSelection | null,
  options: Required<AvatarPickerOptions>,
): PickerView {
  const dialog = element("dialog", "sb-avatar-picker");
  dialog.dataset.avatarPicker = "true";
  dialog.setAttribute("aria-labelledby", `${id}-title`);
  dialog.setAttribute("aria-describedby", `${id}-privacy`);
  const header = element("header", "sb-avatar-header");
  const heading = element("div", "sb-avatar-heading");
  heading.append(element("p", "sb-avatar-eyebrow", "和喜欢的形象一起出发"));
  const title = element("h2", "sb-avatar-title", "挑选你的头像");
  title.id = `${id}-title`;
  heading.append(title);
  const close = button("", "icon");
  close.setAttribute("aria-label", "取消并关闭头像选择器");
  close.dataset.avatarAction = "close";
  close.append(icon("close"));
  header.append(heading, close);

  const body = element("div", "sb-avatar-body");
  const privacy = element("p", "sb-avatar-privacy", options.notice);
  privacy.id = `${id}-privacy`;
  const sourceGroup = element("div", "sb-avatar-sources");
  sourceGroup.setAttribute("role", "group");
  sourceGroup.setAttribute("aria-label", "选择头像来源");
  const makeSource = (source: AvatarSource, name: string, hint: string, symbol: IconName) => {
    const choice = button("", "source");
    choice.dataset.avatarSource = source;
    choice.setAttribute("aria-pressed", String(source === "builtin"));
    if (source !== "builtin" && !options.allowPhoto) choice.dataset.unavailable = "true";
    choice.append(icon(symbol));
    const copy = element("span", "sb-avatar-source-copy");
    copy.append(
      element("strong", "", name),
      element("span", "", source !== "builtin" && !options.allowPhoto ? "服务暂未开放" : hint),
    );
    choice.append(copy);
    sourceGroup.append(choice);
    return choice;
  };
  const sources = {
    builtin: makeSource("builtin", "虚拟头像", "九位小伙伴", "sparkle"),
    album: makeSource("album", "从相册选择", "预览后裁切", "image"),
    camera: makeSource("camera", "摄像头", "拍摄后预览", "camera"),
  };
  const status = element("p", "sb-avatar-status");
  status.setAttribute("role", "status");
  status.setAttribute("aria-live", "polite");
  status.hidden = true;
  const error = element("p", "sb-avatar-error");
  error.setAttribute("role", "alert");
  error.hidden = true;
  const content = element("div", "sb-avatar-content");
  content.id = `${id}-content`;
  Object.values(sources).forEach((source) => source.setAttribute("aria-controls", content.id));
  body.append(privacy, sourceGroup, error, status, content);

  const footer = element("footer", "sb-avatar-footer");
  const selection = element("p", "sb-avatar-selection", "选择一位喜欢的伙伴，再确认使用。");
  selection.setAttribute("aria-live", "polite");
  const existing = element(
    "p",
    "sb-avatar-existing",
    current ? `原头像：${current.label}。取消会保留原头像。` : "取消后不会设置新头像。",
  );
  const actions = element("div", "sb-avatar-actions");
  const cancel = button("取消", "secondary");
  cancel.dataset.avatarAction = "cancel";
  const confirm = button("使用此头像", "primary");
  confirm.dataset.avatarAction = "confirm";
  confirm.disabled = true;
  actions.append(cancel, confirm);
  footer.append(selection, actions, existing);
  dialog.append(header, body, footer);
  return { dialog, close, cancel, confirm, sources, content, status, error, selection };
}

export function createCatalogView(
  catalog: AvatarCatalog,
  selectedId: string | null,
  select: (avatar: CatalogAvatar) => void,
  available: (avatar: CatalogAvatar, valid: boolean) => void,
): HTMLElement {
  const container = element("div", "sb-avatar-catalog");
  for (const [index, group] of catalog.groups.entries()) {
    const section = element("section", "sb-avatar-group");
    section.dataset.avatarGroup = group.groupId;
    const heading = element("h3", "sb-avatar-group-title", group.title);
    heading.append(element("span", "sb-avatar-group-count", `0${index + 1} / 03`));
    const grid = element("div", "sb-avatar-grid");
    grid.setAttribute("role", "group");
    grid.setAttribute("aria-label", group.title);
    for (const avatar of group.avatars) {
      const choice = button("", "avatar");
      choice.dataset.avatarId = avatar.assetId;
      choice.setAttribute("aria-label", `选择${avatar.name}`);
      choice.setAttribute("aria-pressed", String(avatar.assetId === selectedId));
      choice.disabled = true;
      const picture = element("span", "sb-avatar-picture");
      const image = element("img", "sb-avatar-image");
      image.alt = `${avatar.name}的虚拟头像`;
      image.width = 192;
      image.height = 192;
      image.decoding = "async";
      image.draggable = false;
      const loading = element("span", "sb-avatar-image-status", "加载中");
      const checked = element("span", "sb-avatar-checked");
      checked.append(icon("check"));
      const fail = () => {
        image.hidden = true;
        loading.textContent = "图片不可用";
        loading.hidden = false;
        choice.disabled = true;
        available(avatar, false);
      };
      image.addEventListener("load", () => {
        void image.decode().then(() => {
          if (!image.naturalWidth || !image.naturalHeight) {
            fail();
            return;
          }
          loading.hidden = true;
          choice.disabled = false;
          available(avatar, true);
        }, fail);
      });
      image.addEventListener("error", fail, { once: true });
      choice.addEventListener("click", () => select(avatar));
      picture.append(image, loading, checked);
      choice.append(picture, element("span", "sb-avatar-name", avatar.name));
      grid.append(choice);
      image.src = avatar.src;
    }
    section.append(heading, grid);
    container.append(section);
  }
  return container;
}

export interface AlbumEntry {
  readonly element: HTMLElement;
  readonly input: HTMLInputElement;
  readonly choose: HTMLButtonElement;
}

export function createAlbumEntry(): AlbumEntry {
  const container = element("div", "sb-avatar-photo-entry");
  const decoration = element("span", "sb-avatar-entry-icon");
  decoration.append(icon("image"));
  const input = element("input", "sb-avatar-file-input");
  input.type = "file";
  input.accept = "image/jpeg,image/png,image/webp";
  input.hidden = true;
  input.setAttribute("aria-label", "选择不含个人信息的测试图片");
  const choose = button("选择测试图片");
  choose.dataset.avatarAction = "choose-file";
  choose.addEventListener("click", () => input.click());
  container.append(
    decoration,
    element("h3", "sb-avatar-entry-title", "把喜欢的插画放进头像里"),
    element("p", "sb-avatar-help", "仅在本机预览和裁切，不会在这里上传。"),
    choose,
    element("p", "sb-avatar-help", "JPEG / PNG / WebP · 原图不超过 5 MiB"),
    input,
  );
  return { element: container, input, choose };
}

export function createCameraEntry(): HTMLElement {
  const container = element("div", "sb-avatar-photo-entry");
  const decoration = element("span", "sb-avatar-entry-icon");
  decoration.append(icon("camera"));
  container.append(
    decoration,
    element("h3", "sb-avatar-entry-title", "准备好测试画面，再打开摄像头"),
    element("p", "sb-avatar-help", "请只拍摄插画或无个人信息的测试物品，不要拍摄真实儿童。"),
    element("p", "sb-avatar-help", "点击后才申请摄像头权限，不会开启麦克风。"),
  );
  return container;
}

export interface CameraView {
  readonly element: HTMLElement;
  readonly video: HTMLVideoElement;
  readonly capture: HTMLButtonElement;
  readonly stop: HTMLButtonElement;
}

export function createCameraView(): CameraView {
  const container = element("div", "sb-avatar-camera");
  const video = element("video", "sb-avatar-video");
  video.playsInline = true;
  video.muted = true;
  video.autoplay = true;
  video.setAttribute("aria-label", "摄像头实时测试画面，尚未拍摄");
  const actions = element("div", "sb-avatar-media-actions");
  const capture = button("拍一张，再裁切", "primary");
  capture.dataset.avatarAction = "capture";
  capture.disabled = true;
  const stop = button("关闭摄像头");
  stop.dataset.avatarAction = "stop-camera";
  actions.append(stop, capture);
  container.append(
    video,
    element("p", "sb-avatar-help", "仅拍摄测试物品，不获取真实儿童照片。"),
    actions,
  );
  return { element: container, video, capture, stop };
}

export interface CropView {
  readonly element: HTMLElement;
  readonly canvas: HTMLCanvasElement;
  readonly zoom: HTMLInputElement;
  readonly horizontal: HTMLInputElement;
  readonly vertical: HTMLInputElement;
  readonly outputs: readonly [HTMLOutputElement, HTMLOutputElement, HTMLOutputElement];
  readonly again: HTMLButtonElement;
}

export function createCropView(id: string, source: AvatarSource): CropView {
  const container = element("div", "sb-avatar-crop");
  const figure = element("figure", "sb-avatar-crop-figure");
  const canvas = element("canvas", "sb-avatar-crop-canvas");
  canvas.width = 512;
  canvas.height = 512;
  canvas.setAttribute("role", "img");
  canvas.setAttribute("aria-label", "最终方形头像预览，可通过缩放及位置滑杆调整");
  const caption = element("figcaption", "sb-avatar-help", "最终保留的画面 · 512 × 512 像素");
  figure.append(canvas, caption);
  const controls = element("div", "sb-avatar-crop-controls");
  controls.append(element("h3", "sb-avatar-entry-title", "调整到喜欢的位置"));
  const instruction = element("p", "sb-avatar-help", "滑动调整；也可聚焦滑杆后用方向键微调。");
  instruction.id = `${id}-crop-instructions`;
  controls.append(instruction);
  const slider = (
    name: string,
    text: string,
    min: string,
    max: string,
    step: string,
    initial: string,
  ) => {
    const wrapper = element("div", "sb-avatar-slider");
    const label = element("label", "", text);
    const input = element("input", "");
    input.id = `${id}-${name}`;
    input.type = "range";
    input.min = min;
    input.max = max;
    input.step = step;
    input.value = initial;
    input.dataset.avatarCrop = name;
    input.setAttribute("aria-describedby", instruction.id);
    label.htmlFor = input.id;
    const output = element("output", "");
    output.setAttribute("for", input.id);
    wrapper.append(label, output, input);
    controls.append(wrapper);
    return { input, output };
  };
  const zoom = slider("zoom", "缩放", "1", "3", "0.05", "1");
  const horizontal = slider("horizontal", "水平位置", "0", "100", "1", "50");
  const vertical = slider("vertical", "竖直位置", "0", "100", "1", "50");
  const again = button(source === "camera" ? "重新拍摄" : "重新选择测试图片");
  again.dataset.avatarAction = "choose-again";
  controls.append(again, element("p", "sb-avatar-help", "确认后只返回裁切图片，不保留原图。"));
  container.append(figure, controls);
  return {
    element: container,
    canvas,
    zoom: zoom.input,
    horizontal: horizontal.input,
    vertical: vertical.input,
    outputs: [zoom.output, horizontal.output, vertical.output],
    again,
  };
}
