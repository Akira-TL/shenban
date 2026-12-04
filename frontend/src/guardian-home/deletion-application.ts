import { MemberInvitationError } from "../member-invitations/http.ts";
import {
  deletionAvailability,
  findDeletion,
  latestDeletion,
  submitDeletion,
  verifyDeletion,
} from "./deletion-application-api.ts";
import type { Availability, DeletionContext, DeletionJob } from "./deletion-application-api.ts";
import type { RequestScope } from "./deletion-preview.ts";

export interface DeletionApplicationControls {
  readonly region: HTMLElement;
  readonly form: HTMLFormElement;
  readonly reason: HTMLInputElement;
  readonly credential: HTMLInputElement;
  readonly confirm: HTMLInputElement;
  readonly submit: HTMLButtonElement;
  readonly receipt: HTMLParagraphElement;
  readonly refresh: HTMLButtonElement;
  readonly message: HTMLParagraphElement;
}

export class DeletionApplication {
  private context: DeletionContext | null = null;
  private selection: RequestScope | null = null;
  private availability: Availability | null = null;
  private current: DeletionJob | null = null;
  private pending: { readonly key: string; readonly scope: RequestScope } | null = null;
  private action: AbortController | null = null;
  private notice = "";
  private readonly credentialLabel: HTMLSpanElement | null;

  constructor(
    private readonly ui: DeletionApplicationControls,
    private readonly clearPreview: () => void,
    private readonly onReceipt: (job: DeletionJob) => void,
  ) {
    this.credentialLabel = ui.credential.labels?.item(0)?.querySelector("span") ?? null;
    ui.form.addEventListener("input", () => this.render());
    ui.form.addEventListener("submit", (event) => {
      event.preventDefault();
      void this.apply();
    });
    ui.refresh.addEventListener("click", () => void this.refresh());
  }

  bind(context: DeletionContext | null): void {
    this.action?.abort();
    this.action = null;
    this.context = context;
    this.selection = null;
    this.availability = null;
    this.current = null;
    this.pending = null;
    this.ui.form.reset();
    this.message("");
    this.render();
    if (context) void this.refresh();
  }

  select(scope: RequestScope | null): void {
    this.selection = scope?.childId === this.context?.childId ? scope : null;
    this.ui.form.reset();
    this.render();
    if (this.selection && !this.availability && !this.pending) void this.refresh();
  }

  private message(value: string): void {
    this.notice = value;
  }

  private verificationMode() {
    const { availability, selection } = this;
    if (
      !availability ||
      availability.verificationMode === "unavailable" ||
      !selection?.resourceTypes.length ||
      !selection.resourceTypes.every((scope) => availability.resourceTypes.includes(scope))
    )
      return null;
    return availability.verificationMode;
  }

  private setAvailability(availability: Availability | null): void {
    const previous = this.verificationMode();
    this.availability = availability;
    if (previous !== this.verificationMode()) {
      this.ui.credential.value = "";
      this.ui.confirm.checked = false;
    }
  }

  private render(): void {
    const mode = this.verificationMode();
    const unavailable = this.selection !== null && this.availability !== null && mode === null;
    const canApply =
      mode !== null && !this.pending && !["queued", "failed"].includes(this.current?.status ?? "");
    this.ui.form.hidden = !canApply;
    const label =
      canApply && mode === "trusted_guardian"
        ? "受信监护渠道签发的短期核验凭证"
        : "本机一次性核验凭证";
    if (this.credentialLabel && this.credentialLabel.textContent !== label)
      this.credentialLabel.textContent = label;
    this.ui.submit.disabled =
      this.action !== null ||
      !canApply ||
      !this.ui.confirm.checked ||
      !this.ui.reason.value.trim() ||
      !this.ui.credential.validity.valid ||
      !this.ui.credential.value;
    this.ui.message.textContent =
      this.notice || (unavailable ? "当前所选资料暂不能在线申请删除。" : "");
    this.ui.refresh.hidden = !(this.current || this.pending || this.ui.message.textContent);
    this.ui.refresh.disabled = this.action !== null;
    this.ui.refresh.textContent = this.pending
      ? "查回本次申请"
      : unavailable && !this.current
        ? "重新核对申请条件"
        : "查询处置回执";
    this.ui.region.hidden = !this.context || (this.ui.form.hidden && this.ui.refresh.hidden);
    this.ui.receipt.hidden = !this.current;
    const job = this.current;
    this.ui.receipt.textContent = job ? this.receiptText(job) : "";
  }

  private receiptText(job: DeletionJob): string {
    const media = job.mediaDisposition;
    const models = job.modelDisposition;
    const child = job.childDisposition;
    const devices = job.deviceMediaDisposition;
    const details: string[] = [];
    if (media?.recordings)
      details.push(`已处置录音 ${media.recordingsDisposed}/${media.recordings}`);
    if (media?.uploads) details.push(`已清理上传暂存 ${media.uploadsDisposed}/${media.uploads}`);
    if (models?.jobs) details.push(`已清理适配任务产物 ${models.jobsDisposed}/${models.jobs}`);
    if (child?.avatarAssets)
      details.push(`已清理头像文件 ${child.avatarAssetsDisposed}/${child.avatarAssets}`);
    if (!job.result && job.voiceDisposition?.pendingGateway)
      details.push(`待确认处置的声线任务 ${job.voiceDisposition.pendingGateway} 项`);
    if (devices?.pendingRecordings) details.push(`${devices.pendingRecordings} 次外设停录待核对`);
    if (devices?.pendingPlaybacks) details.push(`${devices.pendingPlaybacks} 次外设停播待核对`);
    if (devices?.pendingPairings) details.push(`${devices.pendingPairings} 项外设配对待核对`);
    if (devices?.pendingBindings) details.push(`${devices.pendingBindings} 项外设解绑待核对`);
    const counts = details.length ? ` ${details.join("，")}。` : "";
    if (job.status === "queued") return "申请已受理，等待服务端处置。" + counts;
    if (!job.result) return "处置失败，受影响资料仍不可访问。" + counts;
    const pendingDeviceMedia = Boolean(
      devices?.pendingRecordings ||
      devices?.pendingPlaybacks ||
      devices?.pendingBindings ||
      devices?.pendingPairings,
    );
    const completed = pendingDeviceMedia
      ? "已收到服务端资料处置结果。备份和保留例外仍待核对。"
      : "已完成服务端登记的处置。备份和保留例外仍待核对。";
    const {
      expressionRecords,
      expressionSessions,
      expressionExports,
      collectionSamples,
      profileVersions,
      voiceJobs,
      voiceProfileVersions,
    } = job.result;
    if (
      !media &&
      !models &&
      !pendingDeviceMedia &&
      !job.resourceTypes.includes("voice_profiles") &&
      voiceJobs === undefined &&
      voiceProfileVersions === undefined
    )
      return `已删除 ${expressionRecords} 条表达记录，已清理 ${expressionExports} 份相关导出。${completed}`;
    if (expressionSessions) details.push(`关联会话 ${expressionSessions} 个`);
    if (collectionSamples) details.push(`样本 ${collectionSamples} 条`);
    if (profileVersions) details.push(`已清理个人识别版本 ${profileVersions} 个`);
    if (voiceJobs !== undefined) details.push(`已处置个人声线任务 ${voiceJobs} 项`);
    if (voiceProfileVersions !== undefined)
      details.push(`已处置个人声线版本 ${voiceProfileVersions} 个`);
    if (job.result.childProfiles) details.push("儿童档案的个人资料已清除");
    if (expressionRecords) details.push(`表达记录 ${expressionRecords} 条`);
    if (expressionExports) details.push(`相关导出 ${expressionExports} 份`);
    return details.length ? `${details.join("，")}。${completed}` : completed;
  }

  private active(action: AbortController): boolean {
    return this.action === action && !action.signal.aborted;
  }

  private async refresh(): Promise<void> {
    const context = this.context;
    if (!context || this.action) return;
    const action = new AbortController();
    this.action = action;
    this.render();
    try {
      const pending = this.pending;
      const current = pending
        ? await findDeletion(pending.scope, pending.key, action.signal)
        : await latestDeletion(context, action.signal);
      const availability = await deletionAvailability(context.childId, action.signal);
      if (!this.active(action)) return;
      this.current = current;
      if (current) this.onReceipt(current);
      this.setAvailability(availability);
      this.pending = null;
      if (current && pending && (current.childDisposition || this.selection === pending.scope))
        this.clearPreview();
      this.message("");
    } catch (error) {
      if (this.active(action)) {
        this.setAvailability(null);
        this.message(
          this.pending && error instanceof MemberInvitationError && error.status === 404
            ? "暂未查到本次申请，可继续查询。"
            : "暂时无法核对处置回执，可重新查询。",
        );
      }
    } finally {
      if (this.active(action)) {
        this.action = null;
        this.render();
      }
    }
  }

  private async apply(): Promise<void> {
    const scope = this.selection;
    const mode = this.verificationMode();
    if (!scope || !mode || this.action || this.ui.form.hidden || this.ui.submit.disabled) return;
    const reason = this.ui.reason.value.trim();
    const credential = this.ui.credential.value;
    this.ui.credential.value = "";
    this.ui.confirm.checked = false;
    const action = new AbortController();
    this.action = action;
    this.message("正在核验并提交申请…");
    this.render();
    try {
      const proof = await verifyDeletion(scope, credential, action.signal);
      if (!this.active(action)) return;
      if (this.selection !== scope) {
        this.message("资料范围已变化，请重新核对。");
        return;
      }
      const operationId = crypto.randomUUID();
      this.pending = { key: operationId, scope };
      const job = await submitDeletion(scope, reason, proof, operationId, action.signal);
      if (!this.active(action)) return;
      this.current = job;
      this.onReceipt(job);
      this.pending = null;
      if (job.childDisposition || this.selection === scope) this.clearPreview();
      this.message("");
    } catch (error) {
      if (!this.active(action)) return;
      if (
        error instanceof MemberInvitationError &&
        error.kind === "http" &&
        !error.outcomeUnknown
      ) {
        const proofRejected =
          this.pending !== null &&
          error.status === 403 &&
          error.details?.code === "DELETION_PROOF_INVALID";
        this.pending = null;
        if (proofRejected) {
          const samePreview = this.selection === scope;
          if (samePreview) {
            this.setAvailability(null);
            this.clearPreview();
          }
          this.message(
            samePreview ? "删除核验已失效，请重新读取影响清单，再使用新的核验凭证。" : "",
          );
          return;
        }
      }
      this.message(
        this.pending
          ? "提交结果待核对，请查询原申请。"
          : mode === "trusted_guardian"
            ? "本次未能受理，请重新核对所选资料和受信监护短期核验凭证。"
            : "本次未能受理，请重新核对所选资料和一次性凭证。",
      );
    } finally {
      if (this.active(action)) {
        this.action = null;
        this.render();
      }
    }
  }
}
