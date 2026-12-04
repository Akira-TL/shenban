import { restoreSession } from "../../../account/api.ts";
import { consentRequest, invalidConsentResponse } from "../../../consents/http.ts";
import { isObject, isUuid } from "../../../member-invitations/primitives.ts";
import { FamilyClock } from "../../flow/clock.ts";
import { failureMessage, failureStatus, type FamilyScope } from "../../flow/state.ts";
import type { FamilyWorkspace } from "../../flow/workspace.ts";

interface StopCounts {
  readonly confirmedCount: number;
  readonly pendingCount: number;
}

interface ConsentImpactJob {
  readonly jobId: string;
  readonly childId: string;
  readonly inputSnapshot: { readonly consentId: string; readonly purpose: "service" };
  readonly devicePlaybackStops?: StopCounts | null;
}

function nonnegative(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function isStopCounts(value: unknown): value is StopCounts {
  return (
    isObject(value) &&
    "confirmedCount" in value &&
    nonnegative(value.confirmedCount) &&
    "pendingCount" in value &&
    nonnegative(value.pendingCount)
  );
}

function isConsentImpactJob(value: unknown): value is ConsentImpactJob {
  return (
    isObject(value) &&
    "jobId" in value &&
    isUuid(value.jobId) &&
    "childId" in value &&
    isUuid(value.childId) &&
    "inputSnapshot" in value &&
    isObject(value.inputSnapshot) &&
    "consentId" in value.inputSnapshot &&
    isUuid(value.inputSnapshot.consentId) &&
    "purpose" in value.inputSnapshot &&
    value.inputSnapshot.purpose === "service" &&
    (!("devicePlaybackStops" in value) ||
      value.devicePlaybackStops === null ||
      isStopCounts(value.devicePlaybackStops))
  );
}

interface Withdrawal {
  readonly userId: string;
  readonly childId: string;
  readonly consentId: string;
  readonly jobId: string;
}

async function readStops(withdrawal: Withdrawal, signal: AbortSignal): Promise<StopCounts | null> {
  const { childId, consentId, jobId } = withdrawal;
  const reply = await consentRequest(
    `/jobs/${encodeURIComponent(jobId)}`,
    isConsentImpactJob,
    signal,
  );
  if (
    reply.data.jobId !== jobId ||
    reply.data.childId !== childId ||
    reply.data.inputSnapshot.consentId !== consentId
  )
    throw invalidConsentResponse(reply);
  return reply.data.devicePlaybackStops ?? null;
}

function describe(counts: StopCounts | null): string {
  if (!counts) return "原处置任务尚无可核对的设备停播结果。";
  const { confirmedCount, pendingCount } = counts;
  if (!confirmedCount && !pendingCount) return "本次没有已确认的设备停播回执。";
  const confirmed = confirmedCount > 0 ? `${confirmedCount} 次设备播报已确认停止` : "";
  const pending = pendingCount > 0 ? `${pendingCount} 次停播待确认` : "";
  return [confirmed, pending].filter(Boolean).join("，") + "。";
}

export class ConsentPlaybackStops {
  private withdrawal: Withdrawal | null = null;
  private request: AbortController | null = null;
  private message: string | null = null;
  private readonly expiry = new FamilyClock(() => {
    this.suspend();
    this.changed();
  });

  constructor(
    private readonly workspace: FamilyWorkspace,
    private readonly changed: () => void,
  ) {}

  private current(withdrawal: Withdrawal): boolean {
    const { session, selectedId, state } = this.workspace;
    return (
      this.withdrawal === withdrawal &&
      !document.hidden &&
      selectedId === withdrawal.childId &&
      (session
        ? session.data.userId === withdrawal.userId &&
          Date.parse(session.meta.sessionExpiresAt) > this.workspace.now()
        : state.phase === "forbidden" || state.phase === "error")
    );
  }

  get status() {
    const withdrawal = this.withdrawal;
    if (!withdrawal || !this.current(withdrawal)) return null;
    return { message: this.message, reading: this.request !== null };
  }

  record(scope: FamilyScope, consentId: string, jobId?: string): (() => void) | undefined {
    const previous = this.withdrawal;
    if (
      !jobId &&
      previous &&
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
        if (this.withdrawal === withdrawal && this.message === null) void this.read();
      };
  }

  suspend(): void {
    this.request?.abort();
    this.request = null;
    this.message = null;
    this.expiry.cancel();
  }

  async read(): Promise<void> {
    const withdrawal = this.withdrawal;
    if (!withdrawal || !this.current(withdrawal) || this.request) return;
    const controller = new AbortController();
    this.expiry.cancel();
    this.request = controller;
    const current = () => this.request === controller && this.current(withdrawal);
    this.message = "正在核对原处置任务的设备停播回执…";
    this.changed();
    try {
      const session = await restoreSession(
        AbortSignal.any([controller.signal, AbortSignal.timeout(15_000)]),
      );
      if (!current()) return;
      if (
        session.data.userId !== withdrawal.userId ||
        session.data.status !== "active" ||
        !session.data.roles.includes("guardian") ||
        Date.parse(session.meta.sessionExpiresAt) <= Date.parse(session.meta.serverTime)
      ) {
        this.withdrawal = null;
        return;
      }
      this.expiry.observe(session.meta.serverTime);
      this.expiry.arm([session.meta.sessionExpiresAt]);
      const counts = await readStops(withdrawal, controller.signal);
      if (current()) this.message = describe(counts);
    } catch (error: unknown) {
      if (!current()) return;
      if (failureStatus(error) === 401) {
        this.withdrawal = null;
        this.workspace.reject(error);
        return;
      }
      this.message = `设备停播结果待核对。${failureMessage(error)}`;
    } finally {
      if (this.request === controller) {
        this.request = null;
        this.changed();
      }
    }
  }
}
