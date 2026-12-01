import { isUuid } from "../../children/contracts.ts";
import { parseRecipientLink } from "../flow/recipient.ts";
import { dialogFrame, element } from "../view/dom.ts";

export function childFromLocation(): string | null {
  const values = new URLSearchParams(location.search).getAll("childId");
  return values.length === 1 && isUuid(values[0]) ? values[0].toLowerCase() : null;
}

export function incomingRecipient(): string | null {
  const url = new URL(location.href);
  if (!["subjectType", "subjectId", "orgId"].some((key) => url.searchParams.has(key))) return null;
  parseRecipientLink(url.href, location.origin);
  return url.href;
}

export function familyReturn(childId: string | null): string {
  const url = new URL("/family", location.origin);
  if (childId && isUuid(childId)) url.searchParams.set("childId", childId);
  try {
    const incoming = incomingRecipient();
    if (incoming) {
      const target = parseRecipientLink(incoming, location.origin);
      url.searchParams.set("subjectType", target.subjectType);
      url.searchParams.set("subjectId", target.subjectId);
      if (target.orgId) url.searchParams.set("orgId", target.orgId);
    }
  } catch {}
  return url.pathname + url.search;
}

export class FamilySwitchGuard {
  private node: HTMLDialogElement | null = null;
  private settle: ((accepted: boolean) => void) | null = null;
  private previous: HTMLElement | null = null;
  private readonly host: HTMLElement;

  constructor(host: HTMLElement) {
    this.host = host;
  }

  cancel(): void {
    this.finish(false);
  }

  private finish(accepted: boolean, expected = this.node): void {
    if (expected !== this.node) return;
    const settle = this.settle;
    const previous = this.previous;
    this.settle = null;
    this.previous = null;
    if (this.node?.open) this.node.close();
    this.node?.replaceChildren();
    this.node?.remove();
    this.node = null;
    if (settle) settle(accepted);
    if (!accepted && previous?.isConnected && !document.hidden)
      previous.focus({ preventScroll: true });
  }

  confirm(required: boolean, writing: boolean, destination: string): Promise<boolean> {
    if (!required) return Promise.resolve(true);
    if (this.node) return Promise.resolve(false);
    const dialog = dialogFrame(
      "family-switch-dialog",
      writing ? "停止等待后继续？" : "放弃未保存内容后继续？",
      writing
        ? `将${destination}。原提交结果仍需核对，已保存的标识会保留；停止等待不会回滚服务端。`
        : `将${destination}，当前未保存的内容会清空。已保存配置不受影响。`,
    );
    const body = element("div", "family-dialog-body");
    const actions = element("div", "family-dialog-actions");
    const stay = element("button", "family-button family-button-quiet", "继续留在这里");
    const leave = element(
      "button",
      "family-button family-button-danger",
      writing ? "停止等待并继续" : "放弃草稿并继续",
    );
    stay.type = leave.type = "button";
    stay.addEventListener("click", () => this.finish(false, dialog));
    leave.addEventListener("click", () => this.finish(true, dialog));
    dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      this.finish(false, dialog);
    });
    dialog
      .querySelector('[data-action="dialog-close"]')
      ?.addEventListener("click", () => this.finish(false, dialog));
    actions.append(stay, leave);
    body.append(actions);
    dialog.append(body);
    this.node = dialog;
    this.previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    this.host.append(dialog);
    return new Promise((resolve) => {
      this.settle = resolve;
      dialog.showModal();
      stay.focus();
    });
  }
}
