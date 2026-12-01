import { readGrantContext } from "../api/index.ts";
import { readConsentPolicy } from "../../consents/api.ts";
import type { Consent, ConsentPolicySnapshot } from "../../consents/contracts.ts";
import {
  renderChildrenDialog,
  renderConsentDocumentDialog,
  renderConsentListDialog,
} from "../view/index.ts";
import type { ViewNotice } from "../view/index.ts";
import type { FamilyWorkspace } from "../flow/workspace.ts";
import type { FamilyScope } from "../flow/state.ts";
import { failureMessage, failureStatus } from "../flow/state.ts";
import { parseRecipientLink } from "../flow/recipient.ts";
import { renderRecipientDialog } from "../flow/recipient-view.ts";
import type { FamilyDialog } from "./dialog.ts";
import type { GrantEditor } from "./editor.ts";

export class FamilyReadDialogs {
  private uiKind: "children" | "consents" | "document" | "recipient" | null = null;
  private uiScope: FamilyScope | null = null;
  private uiRequest: AbortController | null = null;
  private notice: ViewNotice | null = null;
  private reading = false;
  private recipientValue = "";
  private documentRecord: Consent | null = null;
  private documentSnapshot: ConsentPolicySnapshot | null = null;
  private readonly workspace: FamilyWorkspace;
  private readonly dialog: FamilyDialog;
  private readonly editor: GrantEditor;

  constructor(workspace: FamilyWorkspace, dialog: FamilyDialog, editor: GrantEditor) {
    this.workspace = workspace;
    this.dialog = dialog;
    this.editor = editor;
  }
  get currentDocumentId(): string | null {
    return this.documentRecord?.consentId ?? null;
  }
  input(target: EventTarget | null): void {
    if (target instanceof HTMLInputElement && target.id === "family-recipient-link")
      this.recipientValue = target.value;
  }
  private restore(action: string): () => HTMLElement | null {
    return () =>
      document.querySelector<HTMLElement>(`#family-app [data-action="${CSS.escape(action)}"]`) ??
      document.querySelector<HTMLElement>("#family-page-title");
  }
  close(restore = true): void {
    this.uiRequest?.abort();
    this.uiRequest = null;
    this.uiKind = null;
    this.uiScope = null;
    this.documentRecord = null;
    this.documentSnapshot = null;
    this.notice = null;
    this.reading = false;
    this.recipientValue = "";
    this.dialog.close(restore);
  }

  render(): void {
    if (!this.uiKind || !this.dialog.element?.open) return;
    if (this.uiScope && !this.workspace.matches(this.uiScope)) {
      this.close(false);
      return;
    }
    const next = this.uiView();
    if (next) this.dialog.update(next);
  }

  private uiView(): HTMLDialogElement | null {
    const state = this.workspace.state;
    if (this.uiKind === "children")
      return renderChildrenDialog({
        children: state.children,
        selectedChild: state.selectedChild,
        avatars: state.avatars,
        busy: state.busy,
      });
    if (this.uiKind === "recipient")
      return renderRecipientDialog({
        value: this.recipientValue,
        notice: this.notice,
        busy: this.reading,
      });
    if (!state.selectedChild) return null;
    if (this.uiKind === "consents")
      return renderConsentListDialog({
        child: state.selectedChild,
        consents: state.consents,
        actions: state.consentActions,
        serverTime: this.workspace.session?.meta.serverTime ?? "",
        timezone: this.workspace.timezone,
        busy: state.busy,
        notice: this.notice,
      });
    if (this.uiKind === "document")
      return renderConsentDocumentDialog({
        child: state.selectedChild,
        phase: this.reading ? "loading" : this.documentSnapshot ? "ready" : "error",
        timezone: this.workspace.timezone,
        snapshot: this.documentSnapshot,
        notice: this.notice,
      });
    return null;
  }

  open(kind: "children" | "consents" | "recipient", action: string, initialRecipient = ""): void {
    this.editor.close(false);
    this.close(false);
    this.uiKind = kind;
    if (kind === "recipient") this.recipientValue = initialRecipient;
    this.uiScope = kind === "children" ? null : this.workspace.scope();
    const node = this.uiView();
    if (node) this.dialog.show(node, this.restore(action), () => this.close());
  }

  async lookup(): Promise<void> {
    if (this.uiKind !== "recipient" || this.reading || !(await this.workspace.revalidate())) return;
    const scope = this.workspace.scope();
    if (!scope) return;
    this.uiRequest?.abort();
    const controller = new AbortController();
    this.uiRequest = controller;
    this.reading = true;
    this.notice = null;
    this.render();
    try {
      const target = parseRecipientLink(this.recipientValue, location.origin);
      const context = await readGrantContext({
        ...target,
        childId: scope.childId,
        expectedGuardianId: scope.userId,
        signal: controller.signal,
      });
      if (
        !this.workspace.matches(scope) ||
        controller.signal.aborted ||
        this.uiKind !== "recipient"
      )
        return;
      this.uiKind = null;
      this.editor.openContext(context.data, scope);
    } catch (error: unknown) {
      if (!controller.signal.aborted && this.uiKind === "recipient") {
        if (failureStatus(error) === 401) this.workspace.reject(error);
        else if (![403, 404].includes(failureStatus(error)) || (await this.workspace.revalidate()))
          this.notice = { tone: "error", message: failureMessage(error) };
      }
    } finally {
      if (this.uiRequest === controller) {
        this.reading = false;
        this.render();
      }
    }
  }

  async document(consentId: string): Promise<void> {
    if (!(await this.workspace.revalidate())) return;
    const record = this.workspace.state.consents.items.find((item) => item.consentId === consentId);
    const scope = this.workspace.scope();
    if (!record || !scope) return;
    this.close(false);
    this.uiKind = "document";
    this.uiScope = scope;
    this.documentRecord = record;
    this.reading = true;
    const controller = new AbortController();
    this.uiRequest = controller;
    const node = this.uiView();
    if (node) this.dialog.show(node, this.restore("consents-open"), () => this.close());
    try {
      const reply = await readConsentPolicy(record.consentId, controller.signal);
      if (
        !this.workspace.matches(scope) ||
        controller.signal.aborted ||
        this.documentRecord !== record
      )
        return;
      if (
        reply.data.childId !== scope.childId ||
        reply.data.purpose !== record.purpose ||
        reply.data.policyVersion !== record.policyVersion ||
        reply.data.dataOrigin !== record.dataOrigin
      )
        throw new Error("历史文档与当前所选同意不一致，请重新核对。");
      this.documentSnapshot = reply.data;
    } catch (error: unknown) {
      if (!controller.signal.aborted && this.workspace.matches(scope)) {
        if (failureStatus(error) === 401) this.workspace.reject(error);
        else if (
          ![403, 404].includes(failureStatus(error)) ||
          (await this.workspace.revalidate())
        ) {
          if (this.workspace.matches(scope))
            this.notice = { tone: "error", message: failureMessage(error) };
        }
      }
    } finally {
      if (this.uiRequest === controller) {
        this.reading = false;
        this.render();
      }
    }
  }
}
