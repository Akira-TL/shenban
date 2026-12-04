import type { Consent, ConsentPurpose } from "../../../consents/contracts.ts";
import type { FamilyWorkspace } from "../../flow/workspace.ts";
import type { FamilyDialog } from "../dialog.ts";
import type { ConsentForm, ConsentPending } from "./contracts.ts";
import { ConsentFlow } from "./flow.ts";
import { busy } from "./forms.ts";
import { ConsentPendingStore } from "./pending.ts";
import { ConsentPlaybackStops } from "./playback-stops.ts";
import { consentEditorView } from "./view.ts";
import "./style.css";

export type { ConsentPending } from "./contracts.ts";

export class FamilyConsentEditor {
  readonly playbackStops: ConsentPlaybackStops;
  private readonly flow: ConsentFlow;
  private readonly workspace: FamilyWorkspace;
  private readonly dialog: FamilyDialog;
  private readonly changed: () => void;
  private restore = true;
  private shown: ConsentForm | null = null;

  constructor(workspace: FamilyWorkspace, dialog: FamilyDialog, changed: () => void) {
    this.workspace = workspace;
    this.dialog = dialog;
    this.changed = changed;
    const store = new ConsentPendingStore();
    this.playbackStops = new ConsentPlaybackStops(workspace, store, changed);
    this.flow = new ConsentFlow(
      workspace,
      () => {
        this.render();
        this.changed();
      },
      store,
      () => this.dialog.element?.id === "family-consent-editor-dialog" && this.dialog.element.open,
      (scope) =>
        queueMicrotask(() => {
          if (this.workspace.matches(scope) && !this.dialog.element?.open)
            document
              .querySelector<HTMLElement>('[data-action="consents-open"]')
              ?.focus({ preventScroll: true });
        }),
      (scope, consentId, jobId) => this.playbackStops.record(scope, consentId, jobId),
    );
  }

  get active(): boolean {
    return this.flow.state !== null;
  }
  get dirty(): boolean {
    return this.flow.dirty;
  }
  get busy(): boolean {
    return this.flow.state ? busy(this.flow.state) : false;
  }
  get pending(): ConsentPending | null {
    return this.flow.pending;
  }
  get pendingItems(): readonly ConsentPending[] {
    return this.flow.pendingItems;
  }
  get hasPending(): boolean {
    return this.flow.pendingItems.length > 0;
  }
  get storageProblem(): string | null {
    return this.flow.storageProblem;
  }

  openCreate(purpose: ConsentPurpose): Promise<void> {
    return this.flow.openCreate(purpose);
  }
  openRevoke(consent: Consent): Promise<void> {
    return this.flow.openRevoke(consent);
  }
  submit(): Promise<void> {
    return this.flow.submit();
  }
  queryPending(): Promise<void> {
    return this.flow.queryPending();
  }

  input(target: EventTarget | null): void {
    if (
      !(target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement) ||
      target.form?.id !== "family-consent-write-form" ||
      target.disabled
    )
      return;
    if (target instanceof HTMLInputElement && target.name === "confirmed")
      this.flow.edit("confirmed", target.checked);
    else if (target.name === "code" || target.name === "reason" || target.name === "expiresDate")
      this.flow.edit(target.name, target.value);
  }

  private scrub(): void {
    for (const node of this.dialog.element?.querySelectorAll<
      HTMLInputElement | HTMLTextAreaElement
    >("#family-consent-write-form input, #family-consent-write-form textarea") ?? []) {
      node.value = "";
      if (node instanceof HTMLInputElement) node.checked = false;
    }
  }

  close(restore = true): void {
    this.restore = restore;
    this.scrub();
    this.flow.close();
    this.restore = true;
  }

  suspend(): void {
    this.playbackStops.suspend();
    this.close(false);
  }

  render(): void {
    const state = this.flow.state;
    if (!state) {
      this.shown = null;
      if (this.dialog.element?.id === "family-consent-editor-dialog") {
        this.scrub();
        this.dialog.close(this.restore);
      }
      return;
    }
    if (
      this.shown === state &&
      (this.dialog.element?.id !== "family-consent-editor-dialog" || !this.dialog.element.open)
    ) {
      this.suspend();
      return;
    }
    const pending = this.flow.pending;
    const next = consentEditorView(state, pending, this.flow.storageProblem, this.workspace.now());
    if (this.dialog.element?.id !== next.id || !this.dialog.element.open) {
      this.shown = state;
      next.addEventListener("close", () => {
        if (this.flow.state === state) this.suspend();
      });
      const purpose = state.purpose;
      const id = state.consent?.consentId;
      this.dialog.show(
        next,
        () => {
          const choices = [
            ...document.querySelectorAll<HTMLElement>(
              '[data-action="consent-create"], [data-action="consent-revoke"]',
            ),
          ];
          return (
            choices.find((node) =>
              id ? node.dataset.consentId === id : node.dataset.purpose === purpose,
            ) ?? document.querySelector<HTMLElement>('[data-action="consents-open"]')
          );
        },
        () => this.close(),
      );
      return;
    }
    const active = document.activeElement;
    const textarea =
      active instanceof HTMLTextAreaElement && this.dialog.element.contains(active) ? active : null;
    const point = textarea
      ? {
          id: textarea.id,
          start: textarea.selectionStart,
          end: textarea.selectionEnd,
          direction: textarea.selectionDirection,
          scroll: textarea.scrollTop,
        }
      : null;
    this.dialog.update(next);
    if (point) {
      const target = this.dialog.element.querySelector<HTMLTextAreaElement>(
        `#${CSS.escape(point.id)}`,
      );
      target?.focus({ preventScroll: true });
      target?.setSelectionRange(point.start, point.end, point.direction);
      if (target) target.scrollTop = point.scroll;
    }
  }
}
