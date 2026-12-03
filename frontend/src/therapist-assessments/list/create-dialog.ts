import { control, statusText } from "../../plans/navigation.ts";
import { assessmentTypes, isAssessmentType, scaleKinds } from "../contracts.ts";
import type { AssessmentType, CreateAssessment, ScaleOption } from "../contracts.ts";

type Submit = (body: CreateAssessment) => Promise<void>;

export function scaleLabel(scale: ScaleOption): string {
  return `${scale.title} · 第 ${scale.version} 版 · ${scaleKinds[scale.kind]} · ${scale.questionCount} 题`;
}

export class CreateDialog {
  private readonly dialog = control("assessment-create-dialog", HTMLDialogElement);
  private readonly fields = control("assessment-create-fields", HTMLFieldSetElement);
  private readonly subject = control("assessment-create-child", HTMLElement);
  private readonly type = control("assessment-type", HTMLSelectElement);
  private readonly scale = control("assessment-scale", HTMLSelectElement);
  private readonly note = control("assessment-scale-note", HTMLElement);
  private readonly reason = control("assessment-reason", HTMLTextAreaElement);
  private readonly message = control("assessment-create-message", HTMLElement);
  private readonly close = control("assessment-create-close", HTMLButtonElement);
  private readonly confirm = control("assessment-create-submit", HTMLButtonElement);
  private send: Submit | null = null;
  private choices: readonly ScaleOption[] | null = null;
  private catalogError = "";
  private chosenScale = "";
  private saving = false;

  constructor() {
    this.type.replaceChildren(
      ...Object.entries(assessmentTypes).map(([key, label]) => new Option(label, key)),
    );
    this.type.addEventListener("change", () => {
      this.message.textContent = "";
      this.chosenScale = "";
      this.options();
    });
    this.scale.addEventListener("change", () => {
      this.message.textContent = "";
      this.chosenScale = this.scale.value;
      this.confirm.disabled = !this.scale.value;
    });
    this.reason.addEventListener("input", () => {
      this.message.textContent = "";
      this.reason.removeAttribute("aria-invalid");
    });
    this.close.addEventListener("click", () => this.dismiss());
    this.dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      if (!this.saving) this.dismiss();
    });
    control("assessment-create-form", HTMLFormElement).addEventListener("submit", (event) => {
      event.preventDefault();
      void this.submit();
    });
  }

  open(child: string, submit: Submit, type: AssessmentType = "articulation"): void {
    this.dismiss();
    this.type.value = type;
    this.subject.textContent = `当前儿童 · ${child}`;
    this.send = submit;
    this.options();
    this.dialog.showModal();
  }

  setScales(scales: readonly ScaleOption[] | null, error = ""): void {
    this.choices = scales;
    this.catalogError = error;
    this.options();
  }

  dismiss(): void {
    this.dialog.close();
    this.send = null;
    this.subject.textContent = "";
    this.reason.value = "";
    this.reason.removeAttribute("aria-invalid");
    this.message.textContent = "";
    this.chosenScale = "";
    this.scale.value = "";
    this.busy(false);
  }

  private options(): void {
    const scales = this.choices?.filter((scale) => scale.type === this.type.value) ?? [];
    if (!this.chosenScale && scales.length === 1 && scales[0]) {
      this.chosenScale = scales[0].scaleVersionId;
    }
    this.scale.replaceChildren(
      new Option(scales.length ? "选择量表版本" : "暂无可用量表", ""),
      ...scales.map((scale) => new Option(scaleLabel(scale), scale.scaleVersionId)),
    );
    const valid = scales.some((scale) => scale.scaleVersionId === this.chosenScale);
    this.scale.value = valid ? this.chosenScale : "";
    this.scale.disabled = scales.length === 0;
    this.note.textContent =
      this.catalogError ||
      (this.choices === null
        ? "正在读取适用量表…"
        : scales.length
          ? ""
          : "该类型暂无适用的获准量表。");
    if (this.chosenScale && scales.length && !valid) {
      this.note.textContent = "原选量表已不可用，请重新选择。";
    }
    this.confirm.disabled = this.saving || !valid;
  }

  private busy(saving: boolean): void {
    this.saving = saving;
    this.fields.disabled = saving;
    this.close.disabled = saving;
    this.confirm.disabled = saving || !this.scale.value;
    this.confirm.textContent = saving ? "正在创建…" : "创建评估";
  }

  private async submit(): Promise<void> {
    const send = this.send;
    const type = this.type.value;
    const scaleVersionId = this.scale.value;
    if (
      !send ||
      this.saving ||
      !isAssessmentType(type) ||
      !this.choices?.some((scale) => scale.scaleVersionId === scaleVersionId && scale.type === type)
    )
      return;
    const reason = this.reason.value.trim();
    if (!reason) {
      this.message.textContent = "请填写评估原因。";
      this.reason.setAttribute("aria-invalid", "true");
      this.reason.focus();
      return;
    }
    this.message.textContent = "";
    this.busy(true);
    try {
      await send({ type, scaleVersionId, reason });
      if (this.send === send) this.dismiss();
    } catch (error) {
      if (this.send === send) this.message.textContent = statusText(error);
    } finally {
      if (this.send === send) this.busy(false);
    }
  }
}
