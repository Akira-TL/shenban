import { isUuid } from "../grants/api/primitives.ts";
import { CaptureAudio } from "../recognition-collection/capture/audio.ts";
import { VoiceError } from "./api.ts";
import type { Workspace } from "./api.ts";

export const paths = {
  intro: "/personal-voice",
  capture: "/personal-voice/capture",
  review: "/personal-voice/review",
  selection: "/personal-voice/selection",
} as const;

export type PageName = keyof typeof paths;

export interface Page {
  readonly name: PageName;
  readonly data: HTMLElement;
  readonly status: HTMLElement;
  readonly workspace: Workspace;
  readonly signal: AbortSignal;
  readonly audio: VoiceAudio;
  readonly collectionId: string | null;
  readonly itemId: string | null;
  readonly sampleId: string | null;
  readonly link: (name: PageName, ids?: PageIds) => string;
  readonly origin: string;
  readonly run: (action: () => Promise<void>, control?: HTMLButtonElement) => Promise<void>;
  readonly onInterrupt: (stop: () => void) => void;
}

interface PageIds {
  readonly collectionId?: string;
  readonly itemId?: string;
  readonly sampleId?: string;
}

export function node<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  text?: string,
  className?: string,
): HTMLElementTagNameMap[K] {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

export function panel(title?: string): HTMLElement {
  const section = node("section", undefined, "voice-card");
  if (title) section.append(node("h2", title));
  return section;
}

export function action(
  text: string,
  activate: (control: HTMLButtonElement) => void,
  primary = false,
) {
  const control = node("button", text, primary ? "voice-primary" : "voice-action");
  control.type = "button";
  control.addEventListener("click", () => activate(control));
  return control;
}

export function anchor(text: string, href: string, primary = false) {
  const control = node("a", text, primary ? "voice-primary" : "voice-action");
  control.href = href;
  return control;
}

export function field(
  form: HTMLElement,
  caption: string,
  secret = false,
  max = 4096,
): HTMLInputElement {
  const label = node("label", caption, "voice-input");
  const input = node("input");
  input.type = secret ? "password" : "text";
  input.autocomplete = "off";
  input.maxLength = max;
  input.required = true;
  label.append(input);
  form.append(label);
  return input;
}

export function uid(params: URLSearchParams, key: string): string | null {
  const values = params.getAll(key);
  if (values.length === 0) return null;
  if (values.length !== 1 || !isUuid(values[0]))
    throw new VoiceError("页面链接中的资料编号无效。", 422);
  return values[0].toLowerCase();
}

export function message(error: unknown): string {
  return error instanceof Error ? error.message : "当前资料暂时无法读取。";
}

export function audioState(page: Page) {
  const state = node("p", undefined, "voice-media-state");
  state.setAttribute("role", "status");
  page.audio.observe = () => {
    state.textContent = page.audio.message;
  };
  return state;
}

export class VoiceAudio {
  private url: string | null = null;
  private pending: AbortController | null = null;
  private name: string | null = null;
  private readonly player = new CaptureAudio(
    () => this.observe(),
    () => {
      this.releaseUrl();
    },
  );
  observe = () => {};

  get message(): string {
    return this.pending ? "正在获取试听音频…" : this.player.message;
  }

  private releaseUrl() {
    if (this.url) URL.revokeObjectURL(this.url);
    this.url = null;
  }

  stop(): void {
    this.pending?.abort();
    this.pending = null;
    this.player.stop();
    this.releaseUrl();
    this.name = null;
    this.observe();
  }

  play(path: string, label: string): void {
    if (this.name !== path) this.stop();
    this.name = path;
    this.player.toggle(path, label, "pause");
  }

  async render(
    id: string,
    label: string,
    signal: AbortSignal,
    source: (request: AbortSignal) => Promise<Blob>,
  ): Promise<void> {
    if (id === this.name && (this.pending || this.player.active)) {
      this.stop();
      return;
    }
    this.stop();
    this.name = id;
    const pending = new AbortController();
    this.pending = pending;
    const combined = AbortSignal.any([signal, pending.signal]);
    this.observe();
    try {
      const blob = await source(combined);
      combined.throwIfAborted();
      this.url = URL.createObjectURL(blob);
      this.player.toggle(this.url, label);
    } catch (error) {
      if (!combined.aborted) throw error;
    } finally {
      if (this.pending === pending) this.pending = null;
      this.observe();
    }
  }
}
