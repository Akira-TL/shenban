import { MemberInvitationError } from "../member-invitations/http.ts";
import type { DeletionContext, DeletionJob } from "./deletion-application-api.ts";
import { DeletionApplication } from "./deletion-application.ts";
import type { DeletionApplicationControls } from "./deletion-application.ts";
import {
  inventoryLabels,
  isResourceType,
  readDeletionImpact,
  readDeletionSubjects,
  reviewLabels,
} from "./deletion-preview.ts";
import type {
  DeletionSubject,
  ImpactSummary,
  RequestScope,
  ResourceType,
} from "./deletion-preview.ts";
import { privacyReturnPath } from "./routes.ts";
import type { PrivacyEntry, VoicePrivacyEntry } from "./routes.ts";

interface GuardianContext {
  readonly preferredChild: string | null;
  readonly verifiedChild: string | null;
  readonly csrfToken: string;
}

interface DeletionControls {
  readonly trigger: HTMLButtonElement;
  readonly dialog: HTMLDialogElement;
  readonly subject: HTMLSelectElement;
  readonly subjectLabel: HTMLLabelElement;
  readonly form: HTMLFormElement;
  readonly scopeOptions: HTMLFieldSetElement;
  readonly scopeHint: HTMLParagraphElement;
  readonly submit: HTMLButtonElement;
  readonly close: HTMLButtonElement;
  readonly message: HTMLParagraphElement;
  readonly result: HTMLElement;
  readonly inventory: HTMLDListElement;
  readonly empty: HTMLParagraphElement;
  readonly review: HTMLUListElement;
}

export class DeletionDialog {
  private guardian: GuardianContext | null = null;
  private context: DeletionContext | null = null;
  private subjects: readonly DeletionSubject[] = [];
  private directoryRead: AbortController | null = null;
  private returnTo: string | null = null;
  private voiceEntry: VoicePrivacyEntry | null = null;
  private reading: AbortController | null = null;
  private readonly application: DeletionApplication;

  constructor(
    private readonly ui: DeletionControls,
    private readonly refreshAccess: () => void,
    application: DeletionApplicationControls,
    private readonly retireChild: (childId: string) => void,
  ) {
    this.application = new DeletionApplication(
      application,
      () => this.clearResult(),
      (job) => this.showReceipt(job),
    );
    ui.trigger.addEventListener("click", () => void this.open());
    ui.close.addEventListener("click", () => this.close(true));
    ui.dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      this.close(true);
    });
    ui.subject.addEventListener("change", () => this.selectSubject(ui.subject.value));
    ui.form.addEventListener("change", () => this.clearResult());
    ui.form.addEventListener("submit", (event) => {
      event.preventDefault();
      void this.load();
    });
  }

  bind(guardian: GuardianContext | null): void {
    this.guardian = guardian;
    this.ui.trigger.hidden = guardian === null;
    this.close();
  }

  async open(entry?: PrivacyEntry): Promise<void> {
    const guardian = this.guardian;
    if (!guardian || this.ui.dialog.open) return;
    this.close();
    const voice = entry?.page === "G01" ? entry : null;
    this.voiceEntry = voice;
    const returnChild = voice ? guardian.preferredChild : guardian.verifiedChild;
    this.returnTo = entry ? privacyReturnPath(entry, returnChild) : null;
    this.ui.scopeOptions.hidden = voice !== null;
    this.ui.scopeHint.hidden = voice === null;
    this.ui.scopeHint.textContent = voice?.voiceVersionId
      ? "本次核对所选声线版本及其生成任务。"
      : "本次核对该儿童的全部个人声线、声线样本和复用关联。原录音在语音档案中单独管理。";
    this.ui.subject.disabled = voice !== null;
    this.ui.dialog.showModal();
    this.ui.message.textContent = "正在核对可申请处置的档案…";
    const request = new AbortController();
    this.directoryRead = request;
    try {
      const subjects = await readDeletionSubjects(request.signal);
      if (this.directoryRead !== request || !this.ui.dialog.open) return;
      this.subjects = voice
        ? subjects.filter((subject) => subject.childId === guardian.preferredChild)
        : subjects;
      const initial = this.subjects.find((subject) => subject.childId === guardian.preferredChild);
      if (entry && initial) this.returnTo = privacyReturnPath(entry, initial.childId);
      this.ui.subject.replaceChildren(
        new Option("请选择档案", ""),
        ...this.subjects.map(
          (item) =>
            new Option(
              item.state === "archived" ? `${item.nickname}（已归档）` : item.nickname,
              item.childId,
            ),
        ),
      );
      this.ui.subjectLabel.hidden = this.subjects.length === 0;
      this.ui.subject.value = initial?.childId ?? "";
      this.selectSubject(
        initial?.childId ?? "",
        initial && entry && entry.page !== "G01"
          ? entry.page === "H02"
            ? "child_profile"
            : "recognition_profiles"
          : undefined,
      );
    } catch (error) {
      if (this.directoryRead !== request || !this.ui.dialog.open) return;
      if (error instanceof MemberInvitationError && [401, 403].includes(error.status)) {
        this.refreshAccess();
        return;
      }
      this.ui.message.textContent = "暂时无法读取可处置的档案。请关闭后重新打开。";
    } finally {
      if (this.directoryRead === request) this.directoryRead = null;
    }
  }

  private selectSubject(childId: string, scope?: ResourceType): void {
    const child = this.subjects.find((subject) => subject.childId === childId);
    this.context =
      child && this.guardian
        ? {
            childId,
            csrfToken: this.guardian.csrfToken,
            voice: this.voiceEntry ? { versionId: this.voiceEntry.voiceVersionId } : undefined,
          }
        : null;
    this.application.bind(this.context);
    this.ui.form.reset();
    if (scope) {
      const option = this.ui.form.querySelector<HTMLInputElement>(`input[value="${scope}"]`);
      if (option) option.checked = true;
    }
    this.ui.form.hidden = !child || child.state === "erasing" || child.state === "erased";
    this.clearResult();
    if (!this.context)
      this.ui.message.textContent = this.voiceEntry
        ? "当前账号无法核对原儿童的个人声线资料。"
        : this.subjects.length
          ? "请选择要核对的档案。"
          : "暂无可处置的儿童档案。";
  }

  private showReceipt(job: DeletionJob): void {
    if (!job.childDisposition || this.context?.childId !== job.childId) return;
    const state = job.status === "succeeded" ? "erased" : "erasing";
    const nickname = state === "erased" ? "已删除儿童档案" : "正在处置的儿童档案";
    this.subjects = this.subjects.map((item) =>
      item.childId === job.childId ? { ...item, state, nickname } : item,
    );
    const option = Array.from(this.ui.subject.options).find((item) => item.value === job.childId);
    if (option) option.textContent = nickname;
    this.ui.form.hidden = true;
    this.retireChild(job.childId);
  }

  private scopes(): readonly ResourceType[] {
    if (this.voiceEntry) return ["voice_profiles"];
    return new FormData(this.ui.form).getAll("resourceTypes").filter(isResourceType);
  }

  private clearResult(): void {
    this.reading?.abort();
    this.reading = null;
    this.ui.form.setAttribute("aria-busy", "false");
    this.ui.submit.disabled = !this.context || this.scopes().length === 0;
    this.ui.message.textContent = "";
    this.ui.result.hidden = true;
    this.ui.inventory.replaceChildren();
    this.ui.review.replaceChildren();
    this.application.select(null);
  }

  private close(returnToSource = false): void {
    this.directoryRead?.abort();
    this.directoryRead = null;
    this.subjects = [];
    this.context = null;
    this.voiceEntry = null;
    this.ui.subjectLabel.hidden = true;
    this.ui.subject.disabled = false;
    this.ui.subject.replaceChildren();
    this.ui.form.hidden = true;
    this.application.bind(null);
    this.ui.form.reset();
    this.clearResult();
    if (this.ui.dialog.open) this.ui.dialog.close();
    const destination = this.returnTo;
    this.returnTo = null;
    if (returnToSource && destination) {
      if (document.referrer === new URL(destination, location.origin).href && history.length > 1)
        history.back();
      else location.replace(destination);
    }
  }

  private render(summary: ImpactSummary, scope: RequestScope): void {
    const entries = summary.inventory.filter((item) => item.count > 0);
    for (const item of entries) {
      const label = document.createElement("dt");
      label.textContent = inventoryLabels[item.resource];
      const count = document.createElement("dd");
      count.textContent = new Intl.NumberFormat("zh-CN").format(item.count);
      this.ui.inventory.append(label, count);
    }
    for (const state of summary.pendingReview) {
      const item = document.createElement("li");
      item.textContent = reviewLabels[state];
      this.ui.review.append(item);
    }
    this.ui.empty.hidden = entries.length > 0;
    this.ui.review.hidden = summary.pendingReview.length === 0;
    this.ui.result.hidden = false;
    this.ui.message.textContent = "已读取当前资料。";
    this.application.select(entries.length ? scope : null);
  }

  private async load(): Promise<void> {
    const context = this.context;
    const scopes = this.scopes();
    if (!context || !scopes.length || this.reading || !this.ui.dialog.open || this.ui.form.hidden)
      return;
    const scope: RequestScope = {
      childId: context.childId,
      csrfToken: context.csrfToken,
      resourceTypes: scopes,
      voiceVersionId: context.voice?.versionId,
    };
    this.clearResult();
    const reading = new AbortController();
    this.reading = reading;
    this.ui.form.setAttribute("aria-busy", "true");
    this.ui.submit.disabled = true;
    this.ui.message.textContent = "正在核对资料…";
    try {
      const summary = await readDeletionImpact(scope, reading.signal);
      if (this.reading === reading && this.ui.dialog.open) this.render(summary, scope);
    } catch (error) {
      if (this.reading !== reading || !this.ui.dialog.open) return;
      if (
        error instanceof MemberInvitationError &&
        error.status === 404 &&
        this.voiceEntry?.voiceVersionId
      ) {
        this.ui.message.textContent =
          "当前没有这个声线版本可供处置。请核对已有回执或返回选择的版本。";
        return;
      }
      if (error instanceof MemberInvitationError && [401, 403, 404].includes(error.status)) {
        this.bind(null);
        this.refreshAccess();
        return;
      }
      this.ui.message.textContent = "暂时无法读取影响清单，请重试。";
    } finally {
      if (this.reading === reading) {
        this.reading = null;
        this.ui.form.setAttribute("aria-busy", "false");
        this.ui.submit.disabled = false;
      }
    }
  }
}
