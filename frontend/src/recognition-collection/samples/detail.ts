import { action, el } from "../../reading/ui/dom.ts";
import type { SampleView } from "../capture/contracts.ts";
import { closeDialog, showDialog } from "../view.ts";
import { normalizedReason, sampleVersion, validReason } from "./view.ts";

export function replacementDetails(previous: SampleView, sample: SampleView): HTMLElement[] {
  return [
    el("p", "确认后，这段新录音会替换本题当前已确认的样本。确认题数保持一致。"),
    el("p", `当前样本 · ${sampleVersion(previous)}`),
    el("p", `将确认的录音 · ${sampleVersion(sample)}`),
  ];
}

export function sampleNotice(message = ""): HTMLElement {
  const notice = el("p", message, "sample-dialog-status");
  notice.setAttribute("role", "status");
  return notice;
}

interface RemovalForm {
  readonly description: readonly Node[];
  readonly message: string;
  readonly reason: string;
  readonly label: string;
  readonly busy: boolean;
  readonly readOnly: boolean;
  readonly canSubmit: boolean;
  readonly onInput: (value: string) => void;
  readonly submit: (reason: string) => void;
  readonly back: () => void;
}

export function showRemoval(form: RemovalForm): void {
  const node = el("form", undefined, "sample-remove-form");
  node.id = "collection-sample-removal";
  const label = el("label", "移除原因");
  label.htmlFor = "collection-sample-reason";
  const reason = el("textarea");
  reason.id = label.htmlFor;
  reason.value = form.reason;
  reason.readOnly = form.readOnly || form.busy;
  reason.required = true;
  const help = el("p", undefined, "sample-dialog-status");
  help.id = "collection-sample-reason-help";
  reason.setAttribute("aria-describedby", help.id);
  const update = () => {
    const count = [...normalizedReason(reason.value)].length;
    help.textContent = `填写 1–2000 字 · 当前 ${count} 字`;
  };
  reason.addEventListener("input", () => {
    reason.setCustomValidity("");
    form.onInput(reason.value);
    update();
  });
  node.addEventListener("submit", (event) => {
    event.preventDefault();
    if (form.busy || !form.canSubmit) return;
    const value = normalizedReason(reason.value);
    if (!form.readOnly && !validReason(value)) {
      reason.setCustomValidity("请填写 1–2000 个有效字符作为移除原因。");
      reason.reportValidity();
      return;
    }
    form.submit(value);
  });
  update();
  node.append(label, reason, help);
  const back = action("返回", form.back, "secondary");
  const submit = el("button", form.label, "danger");
  submit.type = "submit";
  submit.setAttribute("form", node.id);
  back.disabled = form.busy;
  submit.disabled = form.busy || !form.canSubmit;
  showDialog(
    "移除样本？",
    [
      ...form.description,
      el("p", "移除后，这段录音会从本批次的样本中解除关联。"),
      sampleNotice(form.message),
      node,
    ],
    [back, submit],
  );
}

export function showConfirmationRecovery(
  message: string,
  label: string,
  busy: boolean,
  retry: () => void,
): void {
  const back = action("返回样本列表", closeDialog, "secondary");
  const confirm = action(label, retry, "primary");
  back.disabled = confirm.disabled = busy;
  showDialog("核对本次确认", [sampleNotice(message)], [back, confirm]);
}
