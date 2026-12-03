import { control } from "../training-delivery/page.ts";
import type { PracticeItem } from "./api/catalog.ts";
import type { ActiveInterval } from "./api/sessions.ts";
import type { ChildBinding } from "./api/transport.ts";
import { recognizeScenario } from "./scenario-recognition.ts";

export interface ScenarioRecording {
  readonly attemptId: string;
  readonly recordingId: string;
  readonly intervals: readonly ActiveInterval[];
}

type ScenarioStep = Extract<PracticeItem, { readonly kind: "scenario" }>;

export class ScenarioEditor {
  private readonly region = control("practice-scenario", HTMLElement);
  private readonly phrases = control("practice-scenario-phrases", HTMLDivElement);
  private readonly answer = control("practice-scenario-answer", HTMLTextAreaElement);
  private readonly confirm = control("practice-scenario-confirm", HTMLButtonElement);
  private readonly listen = control("practice-scenario-listen", HTMLButtonElement);
  private readonly info = control("practice-scenario-message", HTMLParagraphElement);
  private readonly drafts = new Map<string, string>();
  private current: ScenarioStep | null = null;
  private capture: ScenarioRecording | null = null;
  private transcription: AbortController | null = null;
  private preview: SpeechSynthesisUtterance | null = null;
  private enabled = false;
  private inputRevision = 0;

  constructor(
    private readonly child: ChildBinding,
    private readonly category: string,
    private readonly signal: AbortSignal,
    private readonly stopDemonstration: () => void,
    private readonly redraw: () => void,
    submit: (answer: string, capture: ScenarioRecording | null) => void,
  ) {
    this.answer.addEventListener("input", () => this.edit(this.answer.value), { signal });
    this.listen.addEventListener("click", () => this.play(), { signal });
    this.confirm.addEventListener(
      "click",
      () => {
        const answer = this.answer.value.trim().normalize("NFC");
        if (!this.enabled || !this.current || !answer || [...answer].length > 2000) return;
        this.stop();
        this.info.textContent = "";
        submit(answer, this.capture);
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
    this.answer.value = this.drafts.get(item.itemId) ?? "";
    this.inputRevision += 1;
    this.info.textContent = "";
    const references = this.current?.referenceExpressions ?? [];
    this.phrases.replaceChildren(
      ...references.map((phrase) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "delivery-button";
        button.textContent = phrase;
        button.addEventListener("click", () => {
          if (!this.enabled) return;
          this.edit(phrase);
          this.answer.focus();
        });
        return button;
      }),
    );
  }

  update(enabled: boolean): void {
    this.enabled = enabled;
    this.answer.disabled = !enabled;
    const hasText = this.answer.value.trim().length > 0;
    this.confirm.disabled = !enabled || !hasText;
    this.listen.disabled = !enabled || !hasText || !("speechSynthesis" in window);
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

  beginRecording(): void {
    this.stop();
    this.capture = null;
    this.info.textContent = "";
  }

  saved(attemptId: string): void {
    if (this.capture?.attemptId === attemptId) this.capture = null;
  }

  async received(capture: ScenarioRecording): Promise<void> {
    if (this.current === null) return;
    this.stop();
    this.capture = capture;
    const before = this.inputRevision;
    const request = new AbortController();
    const signal = AbortSignal.any([request.signal, this.signal, AbortSignal.timeout(240_000)]);
    this.transcription = request;
    this.info.textContent = "正在识别录音。你也可以直接填写回答。";
    try {
      const result = await recognizeScenario(
        this.child,
        this.category,
        capture.recordingId,
        capture.attemptId,
        signal,
      );
      if (this.transcription !== request || signal.aborted) return;
      if (this.inputRevision === before) {
        this.answer.value = result;
        if (this.current) this.drafts.set(this.current.itemId, result);
        this.update(this.enabled);
        this.info.textContent = "请核对识别文字，可以修改后再确认。";
      } else {
        this.info.textContent = "已保留你刚刚填写的回答。";
      }
    } catch {
      if (this.transcription === request && !this.signal.aborted) {
        this.info.textContent = "这段录音暂未得到识别文字。可以重说，或填写你的回答。";
      }
    } finally {
      if (this.transcription === request) this.transcription = null;
    }
  }

  private edit(text: string): void {
    if (!this.current) return;
    this.stopPlayback();
    this.answer.value = text;
    this.inputRevision += 1;
    this.drafts.set(this.current.itemId, text);
    this.redraw();
  }

  private play(): void {
    if (!this.enabled || !("speechSynthesis" in window)) return;
    if (this.playing) {
      this.stopPlayback();
      this.redraw();
      return;
    }
    this.stopDemonstration();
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
      this.redraw();
    };
    utterance.onend = () => end();
    utterance.onerror = () => end(true);
    try {
      window.speechSynthesis.speak(utterance);
    } catch {
      end(true);
    }
    this.redraw();
  }
}
