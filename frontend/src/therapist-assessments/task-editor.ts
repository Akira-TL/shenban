import { isUuid, sameId } from "../grants/api/primitives.ts";
import { PlanError } from "../plans/api.ts";
import { control } from "../plans/navigation.ts";
import { sameNullableId } from "./contracts.ts";
import type { AnswerFields, AssessmentAnswer, AssessmentScoring, Scope } from "./contracts.ts";
import { AssessmentAudio } from "./audio/index.ts";
import "./task-editor.css";

interface EditorQuestion {
  readonly scope: Scope;
  readonly assessmentId: string;
  readonly questionId: string;
  readonly prompt: string;
  readonly signal: AbortSignal;
  readonly mutable: boolean;
  readonly canAdvance: boolean;
  readonly last: boolean;
  readonly mediaAvailable: boolean;
  readonly scoring: AssessmentScoring | null;
  readonly answer: AssessmentAnswer | null;
}

interface EditorEvents {
  readonly observationEdited: () => void;
  readonly scoreSelected: (score: number | null) => void;
  readonly scoreRejected: (error: unknown) => void;
  readonly save: () => void;
  readonly advance: () => void;
  readonly discard: () => void;
}

type EditorMode = "idle" | "autosave" | "save" | "transition";

interface MediaBinding {
  readonly controller: AbortController;
  readonly mutable: boolean;
  recordingId: string | null;
}

export class TaskEditor {
  private readonly form = control("assessment-answer-form", HTMLFormElement);
  private readonly scoring = control("assessment-scoring", HTMLFieldSetElement);
  private readonly instructions = control("assessment-scoring-instructions", HTMLElement);
  private readonly score = control("assessment-score", HTMLInputElement);
  private readonly clearScore = control("assessment-clear-score", HTMLButtonElement);
  private readonly observation = control("assessment-observation", HTMLTextAreaElement);
  private readonly hint = control("assessment-observation-hint", HTMLElement);
  private readonly controls = control("assessment-answer-controls", HTMLElement);
  private readonly save = control("assessment-save-answer", HTMLButtonElement);
  private readonly discard = control("assessment-discard-draft", HTMLButtonElement);
  private readonly next = control("assessment-next", HTMLButtonElement);
  private readonly media = control("assessment-audio", HTMLElement);
  private readonly audio = new AssessmentAudio(this.media);
  private question: EditorQuestion | null = null;
  private binding: MediaBinding | null = null;
  private mode: EditorMode = "idle";
  private recordingId: string | null = null;

  constructor(events: EditorEvents) {
    this.observation.addEventListener("input", () => {
      this.updateControls();
      events.observationEdited();
    });
    this.score.addEventListener("input", () => {
      this.score.removeAttribute("aria-invalid");
      this.updateControls();
    });
    const commitScore = () => {
      if (this.score.readOnly || !this.question?.scoring) return;
      try {
        const selected = this.chosenScore();
        this.score.removeAttribute("aria-invalid");
        events.scoreSelected(selected);
      } catch (error) {
        events.scoreRejected(error);
      }
    };
    this.score.addEventListener("change", commitScore);
    this.score.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" || event.isComposing) return;
      event.preventDefault();
      if (!event.repeat) commitScore();
    });
    this.clearScore.addEventListener("click", () => {
      this.score.value = "";
      this.score.removeAttribute("aria-invalid");
      this.updateControls();
      commitScore();
    });
    this.form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (!this.save.disabled) events.save();
    });
    this.next.addEventListener("click", events.advance);
    this.discard.addEventListener("click", () => {
      this.discardDraft();
      events.discard();
    });
  }

  get questionId(): string | undefined {
    return this.question?.questionId;
  }

  get savedScore(): number | null {
    return this.question?.answer?.score ?? null;
  }

  get dirty(): boolean {
    return (
      !!this.question &&
      (this.observationEdit() !== undefined || this.scoreChanged() || this.recordingChanged())
    );
  }

  observationEdit(): string | undefined {
    const value = this.observation.value.trim().normalize("NFC");
    return value === (this.question?.answer?.observation ?? "") ? undefined : value;
  }

  otherEdits(): AnswerFields {
    return {
      ...(this.scoreChanged() ? { score: this.chosenScore() } : {}),
      ...(this.recordingChanged() ? { recordingId: this.recordingId } : {}),
    };
  }

  show(question: EditorQuestion | null, fromReceipt = false): void {
    if (!question) {
      this.clear();
      return;
    }
    const old = this.question;
    const same =
      old?.signal === question.signal &&
      sameId(old.assessmentId, question.assessmentId) &&
      sameId(old.questionId, question.questionId);
    const preserve = same && old.mutable && question.mutable;
    const keepObservation = preserve && (fromReceipt || this.observationEdit() !== undefined);
    const keepScore = preserve && !!question.scoring && (fromReceipt || this.scoreChanged());
    const keepRecording = preserve && (fromReceipt || this.recordingChanged());
    if (
      !same ||
      !sameNullableId(old.answer?.recordingId ?? null, question.answer?.recordingId ?? null)
    ) {
      this.clearAudio();
    }
    this.question = question;
    if (!keepObservation) this.observation.value = question.answer?.observation ?? "";
    if (!keepScore) this.resetScore();
    if (!keepRecording) this.recordingId = question.answer?.recordingId ?? null;
    const rule = question.scoring;
    this.scoring.hidden = rule === null;
    this.instructions.textContent = rule
      ? `评分范围 ${rule.minScore} 至 ${rule.maxScore}。${rule.instructions}` +
        (question.mutable ? "\n按回车或离开分值栏时保存评分。" : "")
      : "";
    this.hint.hidden = !question.mutable;
    this.controls.hidden = !question.mutable;
    this.next.hidden = !question.canAdvance;
    this.next.textContent = question.last ? "结束逐题作答" : "下一题";
    this.form.hidden = false;
    this.updateControls();
    this.syncAudio();
  }

  setMode(mode: EditorMode): void {
    this.mode = mode;
    this.updateControls();
    this.syncAudio();
  }

  clear(): void {
    this.clearAudio();
    this.question = null;
    this.restoreValues();
    this.instructions.textContent = "";
    this.form.hidden = true;
    this.updateControls();
  }

  discardDraft(): void {
    this.restoreValues();
    this.syncAudio();
    this.updateControls();
  }

  private scoreChanged(): boolean {
    if (!this.question?.scoring) return false;
    const input = this.score.value.trim();
    const previous = this.savedScore;
    if (!input) return previous !== null;
    return !/^-?\d+$/u.test(input) || Number(input) !== previous;
  }

  private chosenScore(): number | null {
    const input = this.score.value.trim();
    if (!input) return null;
    const rule = this.question?.scoring;
    const score = Number(input);
    if (
      !rule ||
      !/^-?\d+$/u.test(input) ||
      !Number.isSafeInteger(score) ||
      score < rule.minScore ||
      score > rule.maxScore
    ) {
      this.score.setAttribute("aria-invalid", "true");
      throw new PlanError("请在量表批准的范围内填写整数评分。", 422);
    }
    return score;
  }

  private recordingChanged(): boolean {
    return !sameNullableId(this.recordingId, this.question?.answer?.recordingId ?? null);
  }

  private restoreValues(): void {
    this.observation.value = this.question?.answer?.observation ?? "";
    this.resetScore();
    this.recordingId = this.question?.answer?.recordingId ?? null;
  }

  private resetScore(): void {
    this.score.value = this.question?.scoring ? String(this.savedScore ?? "") : "";
    this.score.removeAttribute("aria-invalid");
  }

  private updateControls(): void {
    const mutable = this.question?.mutable === true;
    const busy = this.mode !== "idle";
    const locked = !mutable || this.mode === "save" || this.mode === "transition";
    this.observation.readOnly = locked;
    this.score.readOnly = locked;
    this.clearScore.disabled = locked || !this.score.value;
    this.save.disabled = !mutable || busy || !this.dirty;
    this.discard.disabled = this.save.disabled;
    this.next.disabled = !mutable || busy;
    this.media.inert = this.mode === "save" || this.mode === "transition";
  }

  private clearAudio(): void {
    this.binding?.controller.abort();
    this.binding = null;
    this.audio.clear();
  }

  private syncAudio(): void {
    const question = this.question;
    if (!question?.mediaAvailable || question.signal.aborted || this.mode === "transition") {
      if (this.binding) this.clearAudio();
      this.media.hidden = true;
      return;
    }
    this.media.hidden = false;
    if (
      this.binding?.mutable === question.mutable &&
      sameNullableId(this.binding.recordingId, this.recordingId)
    )
      return;
    if (this.binding) this.clearAudio();
    const binding = {
      controller: new AbortController(),
      mutable: question.mutable,
      recordingId: this.recordingId,
    };
    this.binding = binding;
    const signal = AbortSignal.any([question.signal, binding.controller.signal]);
    this.audio.bind({
      scope: question.scope,
      assessmentId: question.assessmentId,
      questionId: question.questionId,
      prompt: question.prompt,
      signal,
      mutable: question.mutable,
      recordingId: this.recordingId,
      onRecording: (id: string | null) => {
        if (this.binding !== binding || signal.aborted || !binding.mutable) return;
        if (id !== null && !isUuid(id)) return;
        binding.recordingId = id;
        this.recordingId = id;
        this.updateControls();
      },
    });
  }
}
