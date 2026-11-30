import { AvatarCamera } from "./camera.ts";
import { loadCatalog } from "./catalog.ts";
import { decodePhoto, exportPhoto, paintCrop } from "./photo.ts";
import type {
  AvatarCatalog,
  AvatarPickerOptions,
  AvatarSelection,
  AvatarSource,
  CatalogAvatar,
  CropPosition,
  DecodedPhoto,
} from "./types.ts";
import {
  button,
  createAlbumEntry,
  createCameraEntry,
  createCameraView,
  createCatalogView,
  createCropView,
  createPickerView,
} from "./view.ts";
import type { AlbumEntry, CropView, PickerView } from "./view.ts";

let nextPickerId = 0;

export class AvatarPicker {
  private readonly id = `sb-avatar-picker-${++nextPickerId}`;
  private readonly view: PickerView;
  private readonly lifetime = new AbortController();
  private readonly camera = new AvatarCamera();
  private readonly returnFocus = document.activeElement;
  private readonly available = new Set<string>();
  private readonly settledImages = new Set<string>();
  private readonly allowPhoto: boolean;
  private observer: MutationObserver | null = null;
  private catalog: AvatarCatalog | null = null;
  private builtin: CatalogAvatar | null = null;
  private source: AvatarSource = "builtin";
  private photo: DecodedPhoto | null = null;
  private crop: CropView | null = null;
  private album: AlbumEntry | null = null;
  private generation = 0;
  private finished = false;
  private busy = false;
  private cameraPending = false;

  constructor(
    private readonly current: AvatarSelection | null,
    options: AvatarPickerOptions,
    private readonly settle: (selection: AvatarSelection | null) => void,
  ) {
    this.allowPhoto = options.allowPhoto ?? true;
    this.view = createPickerView(this.id, current, {
      allowPhoto: this.allowPhoto,
      notice: options.notice?.trim() || "当前为虚构资料测试，请使用插画或不含个人信息的测试图片",
    });
  }

  open(): void {
    const { dialog, close, cancel, confirm, sources } = this.view;
    const options = { signal: this.lifetime.signal };
    close.addEventListener("click", () => this.cancel(), options);
    cancel.addEventListener("click", () => this.cancel(), options);
    confirm.addEventListener("click", () => void this.confirm(), options);
    for (const source of ["builtin", "album", "camera"] as const) {
      sources[source].addEventListener("click", () => this.chooseSource(source), options);
    }
    dialog.addEventListener(
      "cancel",
      (event) => {
        event.preventDefault();
        this.cancel();
      },
      options,
    );
    dialog.addEventListener("close", () => this.cancel(), options);
    window.addEventListener("pagehide", () => this.cancel(), options);
    window.addEventListener("beforeunload", () => this.cancel(), options);
    window.addEventListener("popstate", () => this.cancel(), options);
    window.addEventListener("hashchange", () => this.cancel(), options);
    document.addEventListener("visibilitychange", () => this.visibilityChanged(), options);
    if (!document.body || typeof dialog.showModal !== "function") {
      this.cancel();
      return;
    }
    document.body.append(dialog);
    try {
      dialog.showModal();
    } catch {
      this.cancel();
      return;
    }
    this.observer = new MutationObserver(() => {
      if (
        !dialog.isConnected ||
        (this.returnFocus instanceof HTMLElement && !this.returnFocus.isConnected)
      ) {
        this.cancel();
      }
    });
    this.observer.observe(document.documentElement, { childList: true, subtree: true });
    this.chooseSource("builtin");
    sources.builtin.focus({ preventScroll: true });
  }

  cancel(): void {
    this.finish(null);
  }

  private finish(selection: AvatarSelection | null): void {
    if (this.finished) return;
    this.finished = true;
    this.generation += 1;
    this.lifetime.abort();
    this.observer?.disconnect();
    this.camera.stop();
    this.photo?.bitmap.close();
    this.photo = null;
    this.crop = null;
    if (this.view.dialog.open) this.view.dialog.close();
    this.view.dialog.remove();
    if (
      this.returnFocus instanceof HTMLElement &&
      this.returnFocus.isConnected &&
      !document.hidden
    ) {
      this.returnFocus.focus({ preventScroll: true });
    }
    this.settle(selection);
  }

  private isCurrent(generation: number, source = this.source): boolean {
    return !this.finished && this.generation === generation && this.source === source;
  }

  private status(message: string): void {
    this.view.status.textContent = message;
    this.view.status.hidden = !message;
  }

  private error(message: string): void {
    this.view.error.textContent = message;
    this.view.error.hidden = !message;
  }

  private setBusy(busy: boolean): void {
    this.busy = busy;
    this.view.content.setAttribute("aria-busy", String(busy));
    if (this.crop) {
      for (const input of [this.crop.zoom, this.crop.horizontal, this.crop.vertical]) {
        input.disabled = busy;
      }
      this.crop.again.disabled = busy;
    }
    if (this.album) this.album.choose.disabled = busy;
    this.updateConfirmation();
  }

  private updateConfirmation(): void {
    const { confirm, selection } = this.view;
    if (this.source === "builtin") {
      const ready = this.builtin !== null && this.available.has(this.builtin.assetId);
      confirm.disabled = this.busy || !ready;
      confirm.textContent = "使用此头像";
      selection.textContent = this.builtin
        ? `已选「${this.builtin.name}」，确认后才会替换头像。`
        : "选择一位喜欢的伙伴，再确认使用。";
      return;
    }
    confirm.disabled = this.busy || !this.photo || !this.crop;
    confirm.textContent = this.busy && this.photo ? "正在处理图片…" : "确认使用裁切图片";
    selection.textContent = this.photo
      ? "预览满意后再确认；这里只返回裁切图片，不会上传。"
      : "先选择或拍摄测试图片，预览后再确认。";
  }

  private chooseSource(source: AvatarSource): void {
    if (this.finished) return;
    this.generation += 1;
    this.source = source;
    this.camera.stop();
    this.cameraPending = false;
    this.photo?.bitmap.close();
    this.photo = null;
    this.crop = null;
    this.album = null;
    this.available.clear();
    this.settledImages.clear();
    this.status("");
    this.error("");
    this.view.content.replaceChildren();
    for (const name of ["builtin", "album", "camera"] as const) {
      this.view.sources[name].setAttribute("aria-pressed", String(name === source));
    }
    this.setBusy(false);
    if (source !== "builtin" && !this.allowPhoto) {
      this.status("当前服务条件暂不支持照片头像。你仍可选择虚拟头像，不会请求相册或摄像头权限。");
      const back = button("选择虚拟头像");
      back.addEventListener("click", () => {
        this.chooseSource("builtin");
        this.view.sources.builtin.focus({ preventScroll: true });
      });
      this.view.content.replaceChildren(back);
      return;
    }
    if (source === "builtin") void this.showCatalog(this.generation);
    if (source === "album") this.showAlbum();
    if (source === "camera") this.showCameraEntry();
  }

  private async showCatalog(generation: number): Promise<void> {
    this.setBusy(true);
    this.status("正在读取头像目录…");
    try {
      const catalog = this.catalog ?? (await loadCatalog(this.lifetime.signal));
      if (!this.isCurrent(generation, "builtin")) return;
      this.catalog = catalog;
      if (!this.builtin && this.current?.kind === "builtin") {
        const currentAssetId = this.current.assetId;
        this.builtin =
          catalog.groups
            .flatMap((group) => group.avatars)
            .find((avatar) => avatar.assetId === currentAssetId) ?? null;
      }
      this.available.clear();
      this.settledImages.clear();
      const content = createCatalogView(
        catalog,
        this.builtin?.assetId ?? null,
        (avatar) => this.selectBuiltin(generation, avatar),
        (avatar, valid) => this.imageAvailable(generation, avatar, valid),
      );
      const retry = button("重新加载头像图片");
      retry.classList.add("sb-avatar-retry");
      retry.dataset.avatarAction = "reload-catalog";
      retry.addEventListener("click", () => {
        this.catalog = null;
        this.chooseSource("builtin");
      });
      this.view.content.replaceChildren(content, retry);
      this.status("正在加载伙伴图片，载入后即可选择。");
      this.setBusy(false);
    } catch (error: unknown) {
      if (!this.isCurrent(generation, "builtin")) return;
      this.status("");
      this.error(error instanceof Error ? error.message : "头像目录暂时无法读取，请重试。");
      const retry = button("重新加载头像目录");
      retry.dataset.avatarAction = "reload-catalog";
      retry.addEventListener("click", () => this.chooseSource("builtin"));
      this.view.content.replaceChildren(retry);
      this.setBusy(false);
    }
  }

  private imageAvailable(generation: number, avatar: CatalogAvatar, valid: boolean): void {
    if (!this.isCurrent(generation, "builtin")) return;
    this.settledImages.add(avatar.assetId);
    if (valid) this.available.add(avatar.assetId);
    else this.available.delete(avatar.assetId);
    if (this.settledImages.size === 9) {
      this.status(
        this.available.size === 9 ? "九位伙伴已就绪。" : "部分头像图片未能载入，可重新加载。",
      );
    }
    this.updateConfirmation();
  }

  private selectBuiltin(generation: number, avatar: CatalogAvatar): void {
    if (!this.isCurrent(generation, "builtin") || !this.available.has(avatar.assetId)) return;
    this.builtin = avatar;
    this.error("");
    for (const choice of this.view.content.querySelectorAll<HTMLButtonElement>(
      "[data-avatar-id]",
    )) {
      choice.setAttribute("aria-pressed", String(choice.dataset.avatarId === avatar.assetId));
    }
    this.updateConfirmation();
  }

  private showAlbum(): void {
    const album = createAlbumEntry();
    album.input.addEventListener("change", () => {
      if (this.finished || this.source !== "album" || this.album !== album) return;
      const file = album.input.files?.item(0);
      album.input.value = "";
      if (file) void this.acceptPhoto(file, "album");
    });
    album.input.addEventListener("cancel", () => {
      if (this.finished || this.source !== "album" || this.album !== album) return;
      this.status("未选择新图片，原头像保持不变。");
    });
    this.album = album;
    this.view.content.replaceChildren(album.element);
  }

  private showCameraEntry(): void {
    const content = createCameraEntry();
    const start = button("打开摄像头");
    start.dataset.avatarAction = "start-camera";
    start.addEventListener("click", () => void this.startCamera());
    content.append(start);
    this.view.content.replaceChildren(content);
  }

  private async startCamera(): Promise<void> {
    if (this.finished || !this.allowPhoto) return;
    this.chooseSource("camera");
    const generation = this.generation;
    const cameraView = createCameraView();
    this.view.content.replaceChildren(cameraView.element);
    this.cameraPending = true;
    this.setBusy(true);
    this.status("正在请求摄像头权限。可随时关闭或选择其他来源。");
    cameraView.stop.addEventListener("click", () => {
      this.chooseSource("camera");
      this.status("摄像头已关闭，尚未替换头像。");
    });
    cameraView.capture.addEventListener("click", () => {
      cameraView.capture.disabled = true;
      void this.capturePhoto(generation);
    });
    try {
      const started = await this.camera.start(cameraView.video, () => {
        if (!this.isCurrent(generation, "camera")) return;
        this.chooseSource("camera");
        this.error("摄像头画面已中断，请重试或选择其他来源。原头像保持不变。");
      });
      if (!this.isCurrent(generation, "camera")) return;
      if (!started) {
        this.chooseSource("camera");
        this.status("摄像头已关闭，需要主动点击后才会重新打开。");
        return;
      }
      this.cameraPending = false;
      const ready = () => {
        if (this.isCurrent(generation, "camera") && this.camera.running) {
          cameraView.capture.disabled = cameraView.video.readyState < 2;
        }
      };
      cameraView.video.addEventListener("loadeddata", ready, { once: true });
      ready();
      this.status("摄像头已打开。拍摄后会立即关闭，再由你预览和裁切。");
      this.setBusy(false);
    } catch (error: unknown) {
      if (!this.isCurrent(generation, "camera")) return;
      this.chooseSource("camera");
      this.error(error instanceof Error ? error.message : "摄像头暂时无法打开，可改用其他来源。");
    }
  }

  private async capturePhoto(generation: number): Promise<void> {
    if (!this.isCurrent(generation, "camera")) return;
    this.setBusy(true);
    this.status("正在处理拍摄画面，摄像头随后关闭。");
    try {
      const file = await this.camera.capture();
      if (!this.isCurrent(generation, "camera")) return;
      await this.acceptPhoto(file, "camera");
    } catch (error: unknown) {
      if (!this.isCurrent(generation, "camera")) return;
      this.chooseSource("camera");
      this.error(error instanceof Error ? error.message : "拍摄失败，请重试或选择其他来源。");
    }
  }

  private async acceptPhoto(file: File, source: "album" | "camera"): Promise<void> {
    if (this.finished || !this.allowPhoto || this.source !== source) return;
    const generation = ++this.generation;
    this.camera.stop();
    this.cameraPending = false;
    this.error("");
    this.status("正在检查和解码测试图片…");
    this.setBusy(true);
    let decoded: DecodedPhoto | null = null;
    try {
      decoded = await decodePhoto(file);
      if (!this.isCurrent(generation, source)) {
        decoded.bitmap.close();
        return;
      }
      this.showCrop(decoded);
      decoded = null;
      this.status("图片已解码。请检查方形预览，确认后才会替换头像。");
    } catch (error: unknown) {
      decoded?.bitmap.close();
      if (!this.isCurrent(generation, source)) return;
      if (source === "camera" && !this.photo) this.showCameraEntry();
      this.status("");
      this.error(error instanceof Error ? error.message : "图片处理失败，原头像保持不变。");
    } finally {
      if (this.isCurrent(generation, source)) this.setBusy(false);
    }
  }

  private position(crop: CropView): CropPosition {
    return {
      zoom: crop.zoom.valueAsNumber,
      horizontal: crop.horizontal.valueAsNumber,
      vertical: crop.vertical.valueAsNumber,
    };
  }

  private showCrop(photo: DecodedPhoto): void {
    const crop = createCropView(this.id, this.source);
    const paint = () => {
      const position = this.position(crop);
      paintCrop(crop.canvas, photo, position);
      crop.outputs[0].value = `${position.zoom.toFixed(2)} 倍`;
      crop.outputs[1].value = `${position.horizontal}%`;
      crop.outputs[2].value = `${position.vertical}%`;
      crop.zoom.setAttribute("aria-valuetext", `${position.zoom.toFixed(2)} 倍`);
      crop.horizontal.setAttribute("aria-valuetext", `${position.horizontal}%`);
      crop.vertical.setAttribute("aria-valuetext", `${position.vertical}%`);
    };
    paint();
    for (const input of [crop.zoom, crop.horizontal, crop.vertical]) {
      input.addEventListener("input", () => {
        if (this.finished || this.photo !== photo || this.busy) return;
        paint();
      });
    }
    crop.again.addEventListener("click", () => {
      if (this.source === "camera") void this.startCamera();
      else this.album?.input.click();
    });
    this.photo?.bitmap.close();
    this.photo = photo;
    this.crop = crop;
    this.view.content.replaceChildren(crop.element);
    if (this.source === "album" && this.album) this.view.content.append(this.album.input);
    if (!document.hidden) crop.zoom.focus({ preventScroll: true });
  }

  private async confirm(): Promise<void> {
    if (this.finished || this.busy) return;
    if (this.source === "builtin") {
      if (!this.builtin || !this.available.has(this.builtin.assetId)) return;
      this.finish({
        kind: "builtin",
        assetId: this.builtin.assetId,
        label: this.builtin.name,
        previewUrl: this.builtin.src,
      });
      return;
    }
    if (!this.photo || !this.crop) return;
    const generation = ++this.generation;
    const photo = this.photo;
    const position = this.position(this.crop);
    this.setBusy(true);
    this.error("");
    this.status("正在生成裁切图片…");
    try {
      const file = await exportPhoto(photo, position);
      if (!this.isCurrent(generation)) return;
      const previewUrl = URL.createObjectURL(file);
      this.finish({ kind: "photo", file, label: "测试图片头像", previewUrl });
    } catch (error: unknown) {
      if (!this.isCurrent(generation)) return;
      this.status("");
      this.error(error instanceof Error ? error.message : "图片处理失败，请重试。");
      this.setBusy(false);
    }
  }

  private visibilityChanged(): void {
    if (!document.hidden || this.finished) return;
    const usingCamera = this.camera.running || this.cameraPending;
    this.camera.stop();
    if (usingCamera && this.source === "camera") {
      this.chooseSource("camera");
      this.status("页面已隐藏，摄像头已关闭。回来后需要主动重新打开。");
    }
  }
}
