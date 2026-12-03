import { control } from "../plans/navigation.ts";

interface Departure {
  readonly prepare: (save: boolean) => Promise<boolean>;
  readonly leave: () => void;
}

export class TaskLeaveDialog {
  private readonly dialog = control("assessment-leave-dialog", HTMLDialogElement);
  private readonly save = control("assessment-leave-save", HTMLButtonElement);
  private readonly discard = control("assessment-leave-discard", HTMLButtonElement);
  private readonly stay = control("assessment-leave-stay", HTMLButtonElement);
  private departure: Departure | null = null;

  constructor(onStay: () => void) {
    const remain = () => {
      if (this.stay.disabled) return;
      this.close();
      onStay();
    };
    this.stay.addEventListener("click", remain);
    this.dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      remain();
    });
    this.save.addEventListener("click", () => void this.confirm(true));
    this.discard.addEventListener("click", () => void this.confirm(false));
  }

  get open(): boolean {
    return this.departure !== null;
  }

  ask(departure: Departure): void {
    if (this.open) return;
    this.departure = departure;
    this.dialog.showModal();
  }

  close(): void {
    if (!this.open) return;
    this.departure = null;
    this.dialog.close();
    this.setBusy(null);
  }

  private setBusy(saving: boolean | null): void {
    const busy = saving !== null;
    this.save.disabled = busy;
    this.discard.disabled = busy;
    this.stay.disabled = busy;
    this.save.textContent = saving === true ? "正在保存…" : "保存并离开";
    this.discard.textContent = saving === false ? "正在离开…" : "放弃未保存修改";
  }

  private async confirm(save: boolean): Promise<void> {
    const departure = this.departure;
    if (!departure || this.stay.disabled) return;
    this.setBusy(save);
    let ready = false;
    try {
      ready = await departure.prepare(save);
    } finally {
      if (this.departure === departure) this.close();
      else ready = false;
    }
    if (ready) departure.leave();
  }
}
