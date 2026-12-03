import { sameId } from "../grants/api/primitives.ts";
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

interface AnswerDraft {
  readonly text: string;
  readonly cacheable: boolean;
}

interface SubmittedAnswer {
  readonly itemId: string;
  readonly attemptId: string | undefined;
  readonly answer: string;
  readonly draft: AnswerDraft | undefined;
  readonly cached: string | undefined;
}

function normalizeAnswer(answer: string): string {
  return answer.trim().normalize("NFC");
}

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
  private readonly drafts = new Map<string, AnswerDraft>();
  private submission: SubmittedAnswer | null = null;
  private cacheable = true;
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
        const answer = normalizeAnswer(this.answer.value);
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
        const itemId = this.current.itemId.toLowerCase();
        this.submission = {
          itemId,
          attemptId: this.capture?.attemptId,
          answer,
          draft: this.drafts.get(itemId),
          cached: this.options.drafts?.read(this.current.itemId),
        };
        online.submit(answer, this.capture);
      },
      { signal },
    );
  }

  get playing(): boolean {
    return this.preview !== null;
  }

  show(item: PracticeItem, savedAnswer?: string): void {
    this.stop();
    this.capture = null;
    this.current = item.kind === "scenario" ? item : null;
    this.region.hidden = this.current === null;
    this.restoreAnswer(item.itemId, this.current ? savedAnswer : undefined);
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

  private restoreAnswer(itemId: string, savedAnswer?: string): void {
    const draft = this.drafts.get(itemId.toLowerCase());
    const cached = this.options.drafts?.read(itemId);
    this.answer.value = draft?.text ?? cached ?? savedAnswer ?? "";
    this.cacheable = draft?.cacheable ?? (cached !== undefined || !savedAnswer);
    this.inputRevision += 1;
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
    this.submission = null;
    this.region.hidden = true;
    this.answer.value = this.info.textContent = "";
    this.phrases.replaceChildren();
  }

  beginRecording(): void {
    this.stop();
    this.capture = null;
    this.info.textContent = "";
  }

  saved(attemptId: string, itemId: string, answer?: string): void {
    if (this.capture && sameId(this.capture.attemptId, attemptId)) this.capture = null;
    if (answer === undefined || this.signal.aborted) return;
    const key = itemId.toLowerCase();
    const confirmed = normalizeAnswer(answer);
    const submitted = this.submission?.itemId === key ? this.submission : null;
    if (submitted) {
      if (
        submitted.answer !== confirmed ||
        (submitted.attemptId !== undefined && !sameId(submitted.attemptId, attemptId))
      )
        return;
      this.submission = null;
    }
    const draft = this.drafts.get(key);
    if (draft !== submitted?.draft || (draft && normalizeAnswer(draft.text) !== confirmed)) return;
    this.drafts.delete(key);
    const cache = this.options.drafts;
    const cached = cache?.read(itemId);
    if (
      cached !== undefined &&
      normalizeAnswer(cached) === confirmed &&
      (!submitted || cached === submitted.cached)
    )
      cache?.write(itemId, "");
    if (!this.capture && this.current && sameId(this.current.itemId, itemId)) {
      this.restoreAnswer(itemId, answer);
      this.update(this.enabled);
    }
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
        this.cacheable = false;
        if (this.current) {
          this.drafts.set(this.current.itemId.toLowerCase(), { text: result, cacheable: false });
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
    if (reference || !text) this.cacheable = true;
    this.drafts.set(itemId.toLowerCase(), { text, cacheable: this.cacheable });
    if (this.cacheable) this.options.drafts?.write(itemId, text);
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
