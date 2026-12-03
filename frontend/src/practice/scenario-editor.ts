import { control } from "../training-delivery/page.ts";
import type { PracticeItem } from "./api/catalog.ts";
import type { ActiveInterval } from "./api/sessions.ts";
import type { ChildBinding } from "./api/transport.ts";
import { recognizeScenario } from "./scenario-recognition.ts";
import type { ScenarioDrafts } from "./scenarios/offline-cache.ts";

export interface ScenarioRecording {
  readonly attemptId: string;
  readonly recordingId: string;
  readonly intervals: readonly ActiveInterval[];
}

type ScenarioStep = Extract<PracticeItem, { readonly kind: "scenario" }>;

interface EditorOptions {
  readonly drafts?: ScenarioDrafts;
  readonly redraw: () => void;
  readonly online?: {
    readonly child: ChildBinding;
    readonly category: string;
    readonly stopDemonstration: () => void;
    readonly submit: (answer: string, capture: ScenarioRecording | null) => void;
    readonly recover?: (error: unknown) => boolean;
  };
}

export class ScenarioEditor {
  private readonly region = control("practice-scenario", HTMLElement);
  private readonly phrases = control("practice-scenario-phrases", HTMLDivElement);
  private readonly answer = control("practice-scenario-answer", HTMLTextAreaElement);
  private readonly confirm = control("practice-scenario-confirm", HTMLButtonElement);
  private readonly listen = control("practice-scenario-listen", HTMLButtonElement);
  private readonly info = control("practice-scenario-message", HTMLParagraphElement);
  private readonly drafts = new Map<string, string>();
  private readonly voiceDrafts = new Set<string>();
  private current: ScenarioStep | null = null;
  private capture: ScenarioRecording | null = null;
  private transcription: AbortController | null = null;
  private preview: SpeechSynthesisUtterance | null = null;
  private enabled = false;
  private inputRevision = 0;

  constructor(
    private readonly signal: AbortSignal,
    private readonly options: EditorOptions,
  ) {
    this.answer.setAttribute("autocomplete", "off");
    this.answer.spellcheck = false;
    this.answer.addEventListener("input", () => this.edit(this.answer.value), { signal });
    this.listen.addEventListener("click", () => this.play(), { signal });
    this.confirm.addEventListener(
      "click",
      () => {
        const { online } = this.options;
        const answer = this.answer.value.trim().normalize("NFC");
        if (
          !online ||
          !navigator.onLine ||
          !this.enabled ||
          !this.current ||
          !answer ||
          [...answer].length > 2000
        )
          return;
        this.stop();
        this.info.textContent = "";
        online.submit(answer, this.capture);
      },
      { signal },
    );
  }

  get playing(): boolean {
    return this.preview !== null;
  }

  show(item: PracticeItem): void {
    this.stop();
    this.capture = null;
    this.current = item.kind === "scenario" ? item : null;
    this.region.hidden = this.current === null;
    this.answer.value =
      this.drafts.get(item.itemId) ?? this.options.drafts?.read(item.itemId) ?? "";
    this.inputRevision += 1;
    this.info.textContent = "";
    const references = this.current?.referenceExpressions ?? [];
    this.phrases.replaceChildren(
      ...references.map((phrase) => {
        if (!this.options.online && !this.options.drafts) {
          const label = document.createElement("span");
          label.className = "delivery-tag";
          label.textContent = phrase;
          return label;
        }
        const button = document.createElement("button");
        button.type = "button";
        button.className = "delivery-button";
        button.textContent = phrase;
        button.addEventListener("click", () => {
          if (!this.enabled) return;
          this.edit(phrase, true);
          this.answer.focus();
        });
        return button;
      }),
    );
  }

  update(enabled: boolean): void {
    const online = this.options.online !== undefined;
    this.enabled = enabled;
    this.answer.disabled = !enabled;
    this.answer.hidden = !online && this.options.drafts === undefined;
    const label = this.answer.labels?.[0];
    if (label) label.hidden = this.answer.hidden;
    const hasText = this.answer.value.trim().length > 0;
    this.confirm.hidden = this.listen.hidden = !online;
    this.confirm.disabled = !online || !enabled || !hasText;
    this.listen.disabled = !online || !enabled || !hasText || !("speechSynthesis" in window);
    this.listen.textContent = this.playing ? "停止试听" : "试听我的回答";
    for (const button of this.phrases.querySelectorAll("button")) button.disabled = !enabled;
  }

  stopPlayback(): void {
    if (!this.preview) return;
    this.preview = null;
    window.speechSynthesis.cancel();
  }

  stop(): void {
    this.stopPlayback();
    this.transcription?.abort();
    this.transcription = null;
  }

  dispose(): void {
    this.stop();
    this.current = this.capture = null;
    this.drafts.clear();
    this.voiceDrafts.clear();
    this.region.hidden = true;
    this.answer.value = this.info.textContent = "";
    this.phrases.replaceChildren();
  }

  beginRecording(): void {
    this.stop();
    this.capture = null;
    this.info.textContent = "";
  }

  saved(attemptId: string): void {
    if (this.capture?.attemptId === attemptId) this.capture = null;
  }

  async received(capture: ScenarioRecording): Promise<void> {
    const { online, drafts } = this.options;
    if (!online || this.current === null) return;
    this.stop();
    this.capture = capture;
    const before = this.inputRevision;
    const request = new AbortController();
    const signal = AbortSignal.any([request.signal, this.signal, AbortSignal.timeout(240_000)]);
    this.transcription = request;
    this.info.textContent = "正在识别录音。你也可以直接填写回答。";
    try {
      const result = await recognizeScenario(
        online.child,
        online.category,
        capture.recordingId,
        capture.attemptId,
        signal,
      );
      if (this.transcription !== request || signal.aborted) return;
      if (this.inputRevision === before) {
        this.answer.value = result;
        if (this.current) {
          this.drafts.set(this.current.itemId, result);
          this.voiceDrafts.add(this.current.itemId);
          drafts?.write(this.current.itemId, "");
        }
        this.update(this.enabled);
        this.info.textContent = "请核对识别文字，可以修改后再确认。";
      } else {
        this.info.textContent = "已保留你刚刚填写的回答。";
      }
    } catch (error) {
      if (this.transcription === request && !this.signal.aborted && !online.recover?.(error)) {
        this.info.textContent = "这段录音暂未得到识别文字。可以重说，或填写你的回答。";
      }
    } finally {
      if (this.transcription === request) this.transcription = null;
    }
  }

  private edit(text: string, reference = false): void {
    if (!this.enabled || !this.current) return;
    this.stopPlayback();
    this.answer.value = text;
    this.inputRevision += 1;
    const { itemId } = this.current;
    this.drafts.set(itemId, text);
    if (reference || !text) this.voiceDrafts.delete(itemId);
    if (!this.voiceDrafts.has(itemId)) this.options.drafts?.write(itemId, text);
    this.options.redraw();
  }

  private play(): void {
    const { online, redraw } = this.options;
    if (!online || !this.enabled || !navigator.onLine || !("speechSynthesis" in window)) return;
    if (this.playing) {
      this.stopPlayback();
      redraw();
      return;
    }
    online.stopDemonstration();
    const voice = window.speechSynthesis
      .getVoices()
      .find((item) => item.localService && /^zh(?:[-_]|$)/i.test(item.lang));
    if (!voice) {
      this.info.textContent = "这台设备暂时没有可用的本地普通话音色。";
      return;
    }
    const utterance = new SpeechSynthesisUtterance(this.answer.value.trim());
    utterance.lang = voice.lang;
    utterance.voice = voice;
    this.preview = utterance;
    const end = (failed = false) => {
      if (this.preview !== utterance) return;
      this.preview = null;
      if (failed) this.info.textContent = "这次没有播出，可以重试。";
      redraw();
    };
    utterance.onend = () => end();
    utterance.onerror = () => end(true);
    try {
      window.speechSynthesis.speak(utterance);
    } catch {
      end(true);
    }
    redraw();
  }
}
