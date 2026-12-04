import { restoreSession } from "../../../account/api.ts";
import { isUuid } from "../../../member-invitations/primitives.ts";
import { FamilyClock } from "../../flow/clock.ts";
import { failureMessage, failureStatus, type FamilyScope } from "../../flow/state.ts";
import type { FamilyWorkspace } from "../../flow/workspace.ts";
import {
  readImpactJob,
  readLatestServiceWithdrawal,
  type ImpactJob,
  type StopCounts,
} from "./impact-job.ts";
import { isPendingServiceWithdrawal, type ConsentPendingStore } from "./pending.ts";

interface Withdrawal {
  readonly userId: string;
  readonly childId: string;
  readonly consentId: string;
  readonly jobId?: string;
}

function describe(counts: StopCounts | null | undefined, action: "停播" | "停录"): string | null {
  if (!counts) return null;
  const { confirmedCount, pendingCount } = counts;
  if (!confirmedCount && !pendingCount) return null;
  const activity = action === "停播" ? "播报" : "录音";
  const confirmed = confirmedCount > 0 ? `${confirmedCount} 次外设${activity}已确认停止` : "";
  const pending = pendingCount > 0 ? `${pendingCount} 次外设${action}待确认` : "";
  return [confirmed, pending].filter(Boolean).join("，") + "。";
}

export class ConsentPlaybackStops {
  private withdrawal: Withdrawal | null = null;
  private request: AbortController | null = null;
  private message: string | null = null;
  private receiptLabel: string | null = null;
  private readonly expiry = new FamilyClock(() => {
    this.suspend();
    this.changed();
  });

  constructor(
    private readonly workspace: FamilyWorkspace,
    private readonly store: ConsentPendingStore,
    private readonly changed: () => void,
  ) {}

  private inContext(childId: string, userId?: string): boolean {
    const { session, selectedId, state } = this.workspace;
    return (
      !document.hidden &&
      selectedId === childId &&
      (session
        ? (userId === undefined || session.data.userId === userId) &&
          Date.parse(session.meta.sessionExpiresAt) > this.workspace.now()
        : state.phase === "forbidden" || state.phase === "error")
    );
  }

  get status() {
    const withdrawal = this.withdrawal;
    if (
      !withdrawal ||
      !this.inContext(withdrawal.childId, withdrawal.userId) ||
      (withdrawal.jobId !== undefined && this.message === null)
    )
      return null;
    return {
      message: this.message,
      reading: this.request !== null,
      queryLabel: this.receiptLabel ? `核对${this.receiptLabel}` : "核对原撤回任务",
    };
  }

  private showReceipt(receipt: ImpactJob): void {
    const playback = describe(receipt.devicePlaybackStops, "停播");
    const recording = describe(receipt.deviceRecordingStops, "停录");
    const actions = [playback && "停播", recording && "停录"].filter(Boolean).join("与");
    this.receiptLabel = actions ? `外设${actions}回执` : null;
    this.message = [playback, recording].filter(Boolean).join("") || null;
  }

  record(scope: FamilyScope, consentId: string, jobId?: string): (() => void) | undefined {
    const previous = this.withdrawal;
    if (
      !jobId &&
      previous?.jobId &&
      previous.consentId === consentId &&
      previous.userId === scope.userId &&
      previous.childId === scope.childId
    )
      return;
    this.suspend();
    const withdrawal = jobId
      ? { userId: scope.userId, childId: scope.childId, consentId, jobId }
      : null;
    this.withdrawal = withdrawal;
    if (withdrawal)
      return () => {
        if (
          this.withdrawal === withdrawal &&
          this.message === null &&
          this.inContext(withdrawal.childId, withdrawal.userId)
        )
          void this.read();
      };
  }

  suspend(): void {
    this.request?.abort();
    this.request = null;
    this.message = null;
    this.receiptLabel = null;
    this.expiry.cancel();
  }

  async read(): Promise<void> {
    const { selectedId: childId, session: initial } = this.workspace;
    let expectedUser = initial?.data.userId;
    if (!isUuid(childId) || !this.inContext(childId, expectedUser) || this.request) return;
    const controller = new AbortController();
    this.expiry.cancel();
    this.request = controller;
    const current = () => this.request === controller && this.inContext(childId, expectedUser);
    if (this.status) {
      this.message = `正在核对${this.receiptLabel ?? "原处置任务"}…`;
      this.changed();
    }
    try {
      const session = await restoreSession(
        AbortSignal.any([controller.signal, AbortSignal.timeout(15_000)]),
      );
      if (!current()) return;
      const userId = session.data.userId;
      if (
        (expectedUser !== undefined && userId !== expectedUser) ||
        session.data.status !== "active" ||
        !session.data.roles.includes("guardian") ||
        Date.parse(session.meta.sessionExpiresAt) <= Date.parse(session.meta.serverTime)
      ) {
        this.withdrawal = null;
        return;
      }
      expectedUser = userId;
      this.expiry.observe(session.meta.serverTime);
      this.expiry.arm([session.meta.sessionExpiresAt]);
      const owner = { childId, userId };
      const previous = this.withdrawal;
      const withdrawal =
        previous?.childId === childId && previous.userId === userId ? previous : null;
      if (withdrawal?.jobId) {
        const receipt = await readImpactJob(
          owner,
          withdrawal.consentId,
          withdrawal.jobId,
          controller.signal,
        );
        if (current()) this.showReceipt(receipt);
        return;
      }
      this.receiptLabel = null;
      const pending = this.store.list(owner).find(isPendingServiceWithdrawal);
      if (pending && this.workspace.scope()) {
        this.withdrawal = null;
        return;
      }
      const consentId = pending?.consentId ?? withdrawal?.consentId ?? null;
      this.withdrawal = consentId === null ? null : { ...owner, consentId };
      if (this.withdrawal) {
        this.message = "正在核对这份同意的原处置任务…";
        this.changed();
      }
      const receipt = await readLatestServiceWithdrawal(owner, consentId, controller.signal);
      if (
        !current() ||
        this.store.list(owner).find(isPendingServiceWithdrawal)?.operationId !==
          pending?.operationId
      )
        return;
      if (!receipt) {
        this.message = consentId === null ? null : "尚未查到这份同意的原处置任务，撤回结果待核对。";
        return;
      }
      this.withdrawal = {
        ...owner,
        consentId: receipt.inputSnapshot.consentId,
        jobId: receipt.jobId,
      };
      this.showReceipt(receipt);
      if (pending) {
        this.message ??= "已核对这份必要服务同意的原处置任务。";
        try {
          this.store.remove(pending);
        } catch {
          this.message += "本机待核对标识尚未清理。";
        }
      }
    } catch (error: unknown) {
      if (!current()) return;
      if (failureStatus(error) === 401) {
        this.withdrawal = null;
        this.workspace.reject(error);
        return;
      }
      this.message = `${this.receiptLabel ?? "原处置任务"}待核对。${failureMessage(error)}`;
    } finally {
      if (this.request === controller) {
        this.request = null;
        this.changed();
      }
    }
  }
}
