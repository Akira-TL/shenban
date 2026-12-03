import { sameId } from "../grants/api/primitives.ts";
import type { Annotation, AnnotationType, Detail, Operation } from "./contracts.ts";
import { annotationStatuses, annotationTypes } from "./contracts.ts";
import { button, element, labelled, live } from "./elements.ts";
import { annotationText } from "./view.ts";

export interface Draft {
  readonly text: string;
  readonly note: string;
  readonly types: readonly AnnotationType[];
  readonly inferenceId: string;
}

function normalized(value: string): string {
  return value.normalize("NFC").trim();
}

function size(value: string): number {
  return Array.from(normalized(value)).length;
}

function valid(value: string, maximum: number): boolean {
  return size(value) <= maximum && !value.includes("\0") && !/[\uD800-\uDFFF]/u.test(value);
}

export class AnnotationPanel {
  readonly view = element("section", "", "plan-card sample-card");
  private readonly editor = element("fieldset");
  private readonly reviewFields = element("fieldset");
  private readonly text = element("textarea");
  private readonly note = element("textarea");
  private readonly inference = element("select");
  private readonly types = new Map<AnnotationType, HTMLInputElement>();
  private readonly feedback = live();
  private readonly counter = element("output", "", "sample-message");
  private readonly review = element("dialog", "", "plan-dialog sample-dialog");
  private readonly current: Annotation | undefined;
  private readonly base: Draft;
  private readonly reviewButton: HTMLButtonElement;

  constructor(
    private readonly detail: Detail,
    actor: string,
    selectedInference: string | null,
    private readonly write: (operation: Operation) => void,
    retained?: Draft,
  ) {
    this.current = detail.annotations.find((item) => item.revision === detail.currentRevision);
    const originalInference = selectedInference ?? this.current?.inferenceId ?? "";
    this.base = {
      text: this.current?.confirmedText ?? "",
      note: this.current?.note ?? "",
      types: this.current?.types ?? [],
      inferenceId:
        detail.inferences.find((item) => sameId(item.inferenceId, originalInference))
          ?.inferenceId ?? "",
    };
    this.view.append(element("h2", "人工标注与复核"), this.feedback);
    if (this.current) {
      this.view.append(
        element(
          "p",
          `修订 ${this.current.revision} · ${annotationStatuses[this.current.status]}`,
          "sample-status",
        ),
      );
    }
    this.reviewButton = button("复核处理", () => this.review.showModal(), true);
    this.reviewButton.setAttribute("aria-haspopup", "dialog");
    if (detail.canEdit) this.buildEditor(retained);
    if (detail.canReview && this.current) this.buildReview(this.current);
    if (!detail.canEdit && !detail.canReview && !this.current) {
      this.view.append(element("p", "当前样本没有可编辑或可复核的修订。", "sample-message"));
    }
    if (detail.annotations.length) {
      const history = element("details", "", "sample-history");
      history.append(element("summary", "查看修订记录"));
      for (const item of detail.annotations) history.append(annotationText(item, actor));
      if (!detail.canEdit && this.current) history.open = true;
      this.view.append(history);
    }
    if (this.current?.status === "approved") {
      this.view.append(
        element("p", "通过结果已写入标注库。训练用途须另行核验。", "sample-message"),
      );
    }
    if (retained && !detail.canEdit) {
      const block = element("aside", "", "sample-preserved");
      block.append(
        element("strong", "尚未提交的输入"),
        element("p", retained.text, "sample-verbatim"),
      );
      if (retained.note) block.append(element("p", retained.note, "sample-verbatim"));
      this.view.append(block);
    }
  }

  get draft(): Draft | undefined {
    if (!this.detail.canEdit) return undefined;
    const value = this.values();
    return JSON.stringify(value) === JSON.stringify(this.base) ? undefined : value;
  }

  setBusy(busy: boolean): void {
    this.editor.disabled = busy;
    this.reviewFields.disabled = busy;
    this.reviewButton.disabled = busy;
  }

  closeReview(): void {
    if (this.review.open) this.review.close();
  }

  private values(): Draft {
    return {
      text: this.text.value,
      note: this.note.value,
      types: [...this.types]
        .filter(([, control]) => control.checked)
        .map(([type]) => type)
        .sort(),
      inferenceId: this.inference.value,
    };
  }

  private fill(draft: Draft): void {
    this.text.value = draft.text;
    this.note.value = draft.note;
    this.inference.value = [...this.inference.options].some(
      (option) => option.value === draft.inferenceId,
    )
      ? draft.inferenceId
      : "";
    for (const [type, control] of this.types) control.checked = draft.types.includes(type);
    this.counter.textContent = `${size(this.text.value)} / 100 字`;
  }

  private buildEditor(retained?: Draft): void {
    const form = element("form", "", "sample-form");
    form.noValidate = true;
    this.editor.className = "sample-editor";
    this.text.rows = 3;
    this.text.required = true;
    this.text.setAttribute("aria-label", "人工正确文本");
    this.note.rows = 3;
    this.inference.add(new Option("未关联识别版本", ""));
    for (const source of this.detail.inferences) {
      this.inference.add(new Option(source.modelVersionId, source.inferenceId));
    }
    const categories = element("fieldset", "", "sample-categories");
    categories.append(element("legend", "错误类型（可多选）"));
    for (const type of Object.keys(annotationTypes) as AnnotationType[]) {
      const control = element("input");
      control.type = "checkbox";
      this.types.set(type, control);
      const label = element("label");
      label.append(control, document.createTextNode(annotationTypes[type]));
      categories.append(label);
    }
    const controls = element("div", "", "sample-actions");
    controls.append(
      button("取消编辑", () => {
        this.fill(this.base);
        this.feedback.textContent = "已恢复上次保存的内容。";
      }),
      button("保存草稿", () => this.save("save")),
    );
    const submit = element("button", "提交复核", "plan-button plan-primary");
    submit.type = "submit";
    controls.append(submit);
    this.editor.append(
      labelled("人工正确文本", this.text),
      this.counter,
      labelled("关联识别版本", this.inference),
      categories,
      labelled("标注说明", this.note),
      controls,
    );
    form.append(this.editor);
    this.view.append(form);
    this.fill(retained ?? this.base);
    this.text.addEventListener("input", () => {
      this.counter.textContent = `${size(this.text.value)} / 100 字`;
    });
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      this.save("submit");
    });
  }

  private save(action: "save" | "submit"): void {
    if (this.editor.disabled) return;
    const draft = this.values();
    const text = normalized(draft.text);
    const note = normalized(draft.note);
    if (!text || !valid(text, 100)) {
      this.feedback.textContent = "请填写 1 至 100 字的有效人工正确文本。";
      this.text.focus();
      return;
    }
    if (!valid(note, 1000) || (draft.types.includes("other") && !note)) {
      this.feedback.textContent = note
        ? "标注说明最多 1000 字。"
        : "选择其他类型时请填写标注说明。";
      this.note.focus();
      return;
    }
    this.feedback.textContent = "";
    this.write({
      kind: "save",
      id: crypto.randomUUID(),
      sampleId: this.detail.sample.sampleId,
      body: {
        action,
        expectedRevision: this.detail.currentRevision,
        confirmedText: text,
        types: draft.types,
        note: note || null,
        inferenceId: draft.inferenceId || null,
      },
    });
  }

  private buildReview(current: Annotation): void {
    const title = element("h3", `复核修订 ${current.revision}`);
    title.id = "samples-review-title";
    this.review.setAttribute("aria-labelledby", title.id);
    const form = element("form", "", "sample-form");
    form.noValidate = true;
    const decision = element("select");
    decision.append(
      new Option("请选择", ""),
      new Option("通过", "approve"),
      new Option("退回", "return"),
    );
    const reason = element("textarea");
    reason.rows = 3;
    const label = labelled("退回理由", reason);
    label.hidden = true;
    decision.addEventListener("change", () => {
      label.hidden = decision.value !== "return";
    });
    const notice = live();
    const controls = element("div", "", "sample-actions");
    const submit = element("button", "确认复核", "plan-button plan-primary");
    submit.type = "submit";
    const reset = () => {
      form.reset();
      label.hidden = true;
      notice.textContent = "";
    };
    const cancel = button("取消", () => {
      reset();
      this.closeReview();
    });
    cancel.autofocus = true;
    controls.append(cancel, submit);
    this.reviewFields.className = "sample-editor";
    this.reviewFields.append(labelled("复核决定", decision), label, notice, controls);
    form.append(title, element("p", current.confirmedText, "sample-verbatim"), this.reviewFields);
    this.review.append(form);
    this.view.append(this.reviewButton, this.review);
    this.review.addEventListener("cancel", reset);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (this.reviewFields.disabled) return;
      const selected = decision.value;
      if (selected !== "approve" && selected !== "return") {
        notice.textContent = "请选择复核决定。";
        decision.focus();
        return;
      }
      const text = selected === "return" ? normalized(reason.value) : "";
      if (selected === "return" && (!text || !valid(text, 1000))) {
        notice.textContent = "请填写 1 至 1000 字的退回理由。";
        reason.focus();
        return;
      }
      this.write({
        kind: "review",
        id: crypto.randomUUID(),
        annotationId: current.annotationId,
        body: { decision: selected, revision: current.revision, reason: text || null },
      });
    });
  }
}
