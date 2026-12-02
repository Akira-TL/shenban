import type { InputSource } from "../state.ts";
import { elements } from "../view.ts";
import type { ChildContextState, ExpressionCapability } from "./contracts.ts";

type RecordMode = "idle" | "recording" | "busy";
type Allowed = (capability: ExpressionCapability) => boolean;

function required<T extends HTMLElement>(selector: string): T {
  const element = document.querySelector<T>(selector);
  if (!element) throw new Error(`缺少页面元素：${selector}`);
  return element;
}

export const retryContext = required<HTMLButtonElement>("#child-context-retry");

export function sourceCapability(source: InputSource): ExpressionCapability {
  const capabilities: Record<InputSource, ExpressionCapability> = {
    recognition: "expression.audio",
    typed: "expression.text",
    phrase: "expression.phrase",
    example: "research.example",
  };
  return capabilities[source];
}

function describeContext(state: ChildContextState): readonly [string, string] {
  if (state.kind === "loading") {
    return ["正在核验儿童访问权限", "核验完成后再开始表达，请稍候。"];
  }
  if (state.kind === "error") return ["儿童资料未就绪", state.message];
  if (state.kind === "empty") {
    return ["当前未选择儿童", "请前往儿童管理选择或创建档案；选择完成前不会开启录音、识别或播放。"];
  }
  if (state.kind !== "ready") {
    return ["页面已暂停", "返回后将重新核验儿童访问权限。"];
  }
  const { child } = state;
  const origin = child.dataOrigin === "synthetic" ? "虚构资料，仅用于测试" : "真实儿童资料";
  const capabilities: readonly (readonly [ExpressionCapability, string])[] = [
    ["expression.text", "文字"],
    ["expression.phrase", "常用表达"],
    ["research.example", "研究示例"],
    ["expression.audio", "录音"],
  ];
  const available = capabilities
    .filter(([capability]) => child.capabilities.includes(capability))
    .map(([, label]) => label);
  const access = available.length
    ? `当前可用：${available.join("、")}。`
    : "当前暂无可用的表达方式。";
  const audio = child.capabilities.includes("expression.audio") ? "" : "录音暂未开放。";
  return [`当前儿童：${child.nickname}`, `${origin}。${access}${audio}`];
}

export function renderChildContext(
  state: ChildContextState,
  selected: boolean,
  allowed: Allowed,
  mode: RecordMode,
  source: InputSource | null,
  recordingApproved: boolean,
): void {
  const panel = required<HTMLElement>("#child-context");
  panel.hidden = !selected;
  panel.dataset.state = state.kind;
  if (state.kind === "ready") panel.dataset.origin = state.child.dataOrigin;
  else delete panel.dataset.origin;
  const [title, detail] = describeContext(state);
  required<HTMLElement>("#child-context-title").textContent = selected ? title : "";
  required<HTMLElement>("#child-context-detail").textContent = selected ? detail : "";
  required<HTMLElement>("#child-context-status").setAttribute(
    "aria-busy",
    String(state.kind === "loading"),
  );
  required<HTMLElement>("#child-context-icon").className =
    state.kind === "loading" ? "ph-duotone ph-circle-notch" : "ph-duotone ph-user-circle";
  retryContext.hidden = state.kind !== "error";
  required<HTMLAnchorElement>("#child-context-account").hidden = state.kind !== "error";
  required<HTMLAnchorElement>("#child-context-children").hidden = !selected;

  const idle = mode === "idle";
  const research = state.kind === "research" && allowed("expression.audio");
  const audio = research || recordingApproved;
  elements.record.disabled = mode === "busy" || !audio;
  elements.orb.disabled = mode === "busy" || !audio;
  elements.upload.disabled = !idle || !research;
  elements.file.disabled = !idle || !research;
  elements.type.disabled = !idle || !allowed("expression.text");
  elements.example.disabled = !idle || !allowed("research.example");
  document.querySelectorAll<HTMLButtonElement>("[data-phrase]").forEach((button) => {
    button.disabled = !idle || !allowed("expression.phrase");
  });
  const expression = source !== null && allowed(sourceCapability(source));
  elements.draft.disabled = !expression;
  elements.confirm.disabled = !expression || !elements.draft.value.trim();
  elements.listen.disabled = !expression;
  elements.edit.disabled = !expression;
  elements.speak.disabled = !expression;
  if (!audio) {
    const loading = state.kind === "loading";
    elements.recordLabel.textContent = loading ? "正在核验" : "录音暂未开放";
    elements.recordHint.textContent = loading
      ? "核验完成前不会开启麦克风或上传录音"
      : state.kind === "empty"
        ? "请先在儿童管理中选择或创建档案"
        : state.kind === "ready"
          ? "当前儿童暂未开放录音，可以直接打字或使用快捷短语"
          : "儿童访问权限尚未确认，请先完成核验";
    elements.orb.setAttribute("aria-label", loading ? "正在核验儿童访问权限" : "录音暂未开放");
  }
}
