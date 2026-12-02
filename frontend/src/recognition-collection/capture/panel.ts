import { confirmRetake } from "../view.ts";
import type { CollectionItem } from "../contracts.ts";
import { CaptureAudio } from "./audio.ts";
import type { CaptureContext } from "./contracts.ts";
import { CaptureFlow } from "./flow.ts";
import { FollowView } from "./follow-view.ts";
import { QualityView } from "./quality-view.ts";
import "./styles.css";

interface PanelOptions {
  readonly screen: (quality: boolean) => void;
  readonly leave: () => void;
  readonly selected: () => string | null;
  readonly invalid: (error: unknown) => void;
  readonly itemChanged: (itemId: string) => void;
}

export class CapturePanel {
  private readonly events = new AbortController();
  private readonly flow: CaptureFlow;
  private readonly audio: CaptureAudio;
  private readonly follow: FollowView;
  private readonly quality: QualityView;
  private displayedItem: CollectionItem | undefined;
  private showingQuality = false;

  constructor(
    private readonly root: HTMLElement,
    context: CaptureContext,
    sessionId: string,
    private readonly options: PanelOptions,
  ) {
    this.flow = new CaptureFlow(context, sessionId, {
      selected: options.selected,
      changed: () => this.render(),
      finished: options.leave,
      invalid: options.invalid,
    });
    this.audio = new CaptureAudio(
      () => this.render(),
      () => void this.flow.verifyAccess(),
    );
    this.follow = new FollowView(this.flow, this.audio, options.leave, this.events.signal);
    this.quality = new QualityView(this.flow, this.audio, options.leave, () => this.retake());
    this.root.replaceChildren(this.follow.element, this.quality.element);
    window.addEventListener(
      "offline",
      () => {
        this.audio.stop();
        this.follow.resetGesture();
        if (["starting", "recording"].includes(this.flow.recording.phase))
          this.flow.recording.interrupt("网络连接已中断，可以联网后继续采集。");
        this.render();
      },
      this.events,
    );
  }

  open(item: CollectionItem): void {
    this.flow.open(item);
  }

  verifyAccess(): Promise<void> {
    return this.flow.verifyAccess();
  }

  dispose(): void {
    this.events.abort();
    this.follow.resetGesture();
    this.audio.stop();
    this.flow.dispose();
    this.root.replaceChildren();
  }

  private retake(): void {
    const item = this.flow.item;
    if (!item) return;
    this.audio.stop();
    this.render();
    confirmRetake(Boolean(this.flow.previous), () => {
      if (!this.events.signal.aborted && this.flow.item === item) this.flow.open(item, true);
    });
  }

  private render(): void {
    const { item, quality } = this.flow;
    if (!item) return;
    const showingQuality = Boolean(quality);
    if (item !== this.displayedItem || showingQuality !== this.showingQuality) {
      this.audio.stop();
      this.follow.resetGesture();
      this.displayedItem = item;
      this.showingQuality = showingQuality;
      this.options.itemChanged(item.itemId);
      this.options.screen(showingQuality);
    }
    this.follow.element.hidden = showingQuality;
    this.quality.element.hidden = !showingQuality;
    if (quality) this.quality.render(quality);
    else this.follow.render();
  }
}
