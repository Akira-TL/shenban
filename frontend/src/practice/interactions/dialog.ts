import { control } from "../../training-delivery/page.ts";

interface Action {
  readonly label: string;
  readonly run: () => void;
  readonly primary?: boolean;
}

export class PracticeDialog {
  private readonly dialog = control("practice-dialog", HTMLDialogElement);
  private readonly title = control("practice-dialog-title", HTMLHeadingElement);
  private readonly body = control("practice-dialog-body", HTMLParagraphElement);
  private readonly actions = control("practice-dialog-actions", HTMLDivElement);
  private readonly options = control("practice-dialog-options", HTMLDivElement);

  constructor(signal: AbortSignal) {
    signal.addEventListener("abort", () => this.close(), { once: true });
  }

  get opened(): boolean {
    return this.dialog.open;
  }

  close(): void {
    if (this.dialog.open) this.dialog.close();
    this.actions.replaceChildren();
    this.options.replaceChildren();
  }

  show(
    title: string,
    body: string,
    actions: readonly Action[],
    choices: readonly HTMLElement[] = [],
  ): void {
    this.close();
    this.title.textContent = title;
    this.body.textContent = body;
    this.options.replaceChildren(...choices);
    for (const action of actions) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = action.primary ? "delivery-button practice-primary" : "delivery-button";
      button.textContent = action.label;
      button.addEventListener(
        "click",
        () => {
          this.close();
          action.run();
        },
        { once: true },
      );
      this.actions.append(button);
    }
    this.dialog.showModal();
    this.title.focus();
  }
}
